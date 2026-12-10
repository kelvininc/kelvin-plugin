using Kelvin.Sdk;
using Kelvin.Sdk.Testing;
using Xunit;

namespace Kelvin.App.Tests;

public sealed class AppTests
{
    private static CancellationToken Ct => TestContext.Current.CancellationToken;

    private static Dictionary<string, ParameterValue> Parameters(double limit) =>
        new() { ["max_temperature"] = limit, ["temperature_hysteresis"] = 2.0 };

    /// <summary>app.yaml's declaration plus pump-001; FromAppYaml reads no parameter defaults, so each asset gets its values.</summary>
    private static ManifestBuilder Manifest(double limit) =>
        ManifestBuilder.FromAppYaml("app.yaml").AddAsset("pump-001", Parameters(limit));

    private static async Task<KelvinAppTest> ConnectAsync(RuntimeManifest manifest)
    {
        var harness = new KelvinAppTest(App.Configure, manifest);
        await harness.ConnectAsync(Ct);
        return harness;
    }

    /// <summary>Publishes readings of one asset, then lets every handler finish before the test asserts.</summary>
    private static async Task PublishAsync(KelvinAppTest harness, string asset, params double[] values)
    {
        harness.Publish(values.Select(v => new NumberData(new AssetDatastreamKrn(asset, "temperature"), v)));
        await harness.RunUntilIdleAsync(cancellationToken: Ct);
    }

    [Fact]
    public async Task AboveTheLimitPublishesTheAlertAndItsMessageAtTheReadingsTime()
    {
        var read = new DateTimeOffset(2026, 1, 5, 8, 0, 0, TimeSpan.Zero);
        await using var harness = await ConnectAsync(Manifest(80.0).Build());

        harness.Publish(new NumberData(new AssetDatastreamKrn("pump-001", "temperature"), 95.0) { Timestamp = read });
        await harness.RunUntilIdleAsync(cancellationToken: Ct);

        Assert.Equal([true], harness.GetBooleans("temperature_alert"));
        Assert.Equal(["temperature 95.0 above limit 80.0"], harness.GetStrings("alert_message"));
        Assert.Equal(read, Assert.Single(harness.GetOutputs(Filter.OfType<BooleanData>())).Timestamp);
        Assert.Equal(read, Assert.Single(harness.GetOutputs(Filter.OfType<StringData>())).Timestamp);
    }

    [Fact]
    public async Task BelowTheLimitPublishesTheClearedFlag()
    {
        await using var harness = await ConnectAsync(Manifest(80.0).Build());
        await PublishAsync(harness, "pump-001", 20.0);

        Assert.Equal([false], harness.GetBooleans("temperature_alert"));
        Assert.Equal(["temperature back to normal"], harness.GetStrings("alert_message"));
    }

    [Fact]
    public async Task OnlyAChangeOfStateIsPublished()
    {
        await using var harness = await ConnectAsync(Manifest(80.0).Build());
        await PublishAsync(harness, "pump-001", 90.0, 91.0, 92.0, 10.0);

        Assert.Equal([true, false], harness.GetBooleans("temperature_alert"));
    }

    [Fact]
    public async Task HysteresisHoldsTheAlertNearTheLimit()
    {
        await using var harness = await ConnectAsync(Manifest(80.0).Build());
        await PublishAsync(harness, "pump-001", 81.0, 79.0, 81.0, 78.5, 77.9); // clears at or below 80 - 2

        Assert.Equal([true, false], harness.GetBooleans("temperature_alert"));
    }

    [Fact]
    public async Task TheAlertClearsExactlyAtTheLimitMinusTheHysteresis()
    {
        await using var harness = await ConnectAsync(Manifest(80.0).Build());
        await PublishAsync(harness, "pump-001", 81.0, 78.01, 78.0); // 78.01 still holds it; 78.0 (= 80 - 2) clears it

        Assert.Equal([true, false], harness.GetBooleans("temperature_alert"));
    }

    [Fact]
    public async Task ExactlyAtTheLimitIsNotAnAlert()
    {
        await using var harness = await ConnectAsync(Manifest(80.0).Build());
        await PublishAsync(harness, "pump-001", 80.0); // the limit itself: > not >=

        Assert.Equal([false], harness.GetBooleans("temperature_alert"));
    }

    [Fact]
    public async Task TheLimitIsTheAssetsParameter()
    {
        await using var harness = await ConnectAsync(Manifest(100.0).Build());
        await PublishAsync(harness, "pump-001", 95.0);

        Assert.Equal([false], harness.GetBooleans("temperature_alert"));
    }

    [Fact]
    public async Task AnOperatorEditAppliesToTheNextReading()
    {
        await using var harness = await ConnectAsync(Manifest(100.0).Build());
        await PublishAsync(harness, "pump-001", 95.0);
        harness.Publish(Manifest(90.0).Build()); // a new runtime manifest: the operator lowered the limit
        await PublishAsync(harness, "pump-001", 95.0);

        Assert.Equal([false, true], harness.GetBooleans("temperature_alert"));
    }

    [Fact]
    public async Task TwoAssetsKeepSeparateStateAndLimits()
    {
        var other = "pump-001-b"; // named after the first asset, so renaming pump-001 renames both
        await using var harness = await ConnectAsync(Manifest(80.0).AddAsset(other, Parameters(100.0)).Build());
        await PublishAsync(harness, "pump-001", 95.0); // above its 80
        await PublishAsync(harness, other, 95.0); // below its own 100, whatever pump-001's state
        await PublishAsync(harness, "pump-001", 96.0); // still in alert: nothing new (one shared state would publish again)
        await PublishAsync(harness, other, 101.0); // the other asset crosses its own limit

        var alerts = harness.GetOutputs(Filter.OfType<BooleanData>());
        Assert.Equal(["pump-001", other, other], alerts.Select(a => ((AssetDatastreamKrn)a.Resource).Asset));
        Assert.Equal([true, false, true], alerts.Select(a => a.Value));
    }
}
