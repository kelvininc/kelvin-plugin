using Kelvin.Sdk;
using Kelvin.Sdk.Testing;
using Xunit;

namespace Kelvin.App.Tests;

public sealed class AppTests
{
    private static readonly DateTimeOffset Start = new(2026, 1, 5, 8, 0, 0, TimeSpan.Zero);
    private static readonly TimeSpan Cooldown = TimeSpan.FromSeconds(900);
    private const double CurrentSetpoint = 1600.0; // the current setpoint the tests read back; 5% less is 1520

    private static CancellationToken Ct => TestContext.Current.CancellationToken;

    /// <summary>The asset's parameters: app.yaml's defaults (FromAppYaml reads none) with the overrides.</summary>
    private static Dictionary<string, ParameterValue> Parameters(params (string Name, ParameterValue Value)[] overrides)
    {
        var values = new Dictionary<string, ParameterValue>
        {
            ["max_speed"] = 1800.0,
            ["speed_reduction_percent"] = 5.0,
            ["speed_hysteresis"] = 50.0,
            ["action_cooldown_seconds"] = Cooldown.TotalSeconds,
            ["closed_loop"] = false,
        };
        foreach (var (name, value) in overrides)
        {
            values[name] = value;
        }
        return values;
    }

    private static ManifestBuilder Manifest(params (string Name, ParameterValue Value)[] overrides) =>
        ManifestBuilder.FromAppYaml("app.yaml").AddAsset("motor-01", Parameters(overrides));

    /// <summary>The harness's virtual clock is the app's TimeProvider: the cooldown and the expiration run on it.</summary>
    private static async Task<KelvinAppTest> ConnectAsync(RuntimeManifest manifest)
    {
        var harness = new KelvinAppTest(App.Configure, manifest, new KelvinAppTestOptions { Start = Start });
        await harness.ConnectAsync(Ct);
        return harness;
    }

    private static IReadOnlyList<Recommendation> Recommendations(KelvinAppTest harness) =>
        harness.GetOutputs(Filter.OfType<Recommendation>());

    /// <summary>The setpoints the recommendations propose, in order.</summary>
    private static IEnumerable<double> Proposed(KelvinAppTest harness) =>
        Recommendations(harness).Select(r => r.ControlChanges[0].Value.GetDouble());

    /// <summary>Publishes one reading and lets every handler finish before the test asserts.</summary>
    private static async Task PublishAsync(KelvinAppTest harness, string asset, string stream, double value)
    {
        harness.Publish(new NumberData(new AssetDatastreamKrn(asset, stream), value));
        await harness.RunUntilIdleAsync(cancellationToken: Ct);
    }

    private static async Task SpeedAsync(KelvinAppTest harness, params double[] values)
    {
        foreach (var value in values)
        {
            await PublishAsync(harness, "motor-01", "motor_speed", value);
        }
    }

    /// <summary>The platform reports the current setpoint: a recommendation can now be relative to it.</summary>
    private static Task ArmAsync(KelvinAppTest harness, double setpoint) =>
        PublishAsync(harness, "motor-01", "speed_setpoint", setpoint);

    [Fact]
    public async Task RecommendsRelativeToTheCurrentSetpoint()
    {
        await using var harness = await ConnectAsync(Manifest().Build());
        await ArmAsync(harness, CurrentSetpoint);
        await SpeedAsync(harness, 1900.0);

        var recommendation = Assert.Single(Recommendations(harness));
        Assert.Equal(new AssetKrn("motor-01"), recommendation.Resource);
        Assert.Equal("speed_reduction", recommendation.RecommendationType);
        Assert.False(recommendation.AutoAccepted); // only closed_loop sets it
        Assert.Equal(
            "Motor speed 1900 rpm exceeds 1800 rpm; reduce the setpoint from 1600 to 1520 rpm (5% less).",
            recommendation.Description);
        Assert.Equal(App.Expiration, recommendation.ExpiresIn);
        Assert.Equal(Start, recommendation.Timestamp); // stamped at the publish, on the app's clock: the expiration counts from it
        var change = Assert.Single(recommendation.ControlChanges);
        Assert.Equal(new AssetDatastreamKrn("motor-01", "speed_setpoint"), change.Resource);
        Assert.Equal(1520.0, change.Value.GetDouble()); // 5% below the setpoint read back, not below the measured speed
        Assert.Equal(TimeSpan.FromMinutes(10), change.ExpiresIn); // counted from the acceptance
        Assert.Equal(3, change.Retries);
        Assert.Equal(TimeSpan.FromSeconds(60), change.RetryInterval);
        var why = Assert.IsType<MarkdownEvidence>(Assert.Single(recommendation.Evidences));
        Assert.Equal("Why", why.Title);
        Assert.Contains("setpoint **1600 rpm**", why.Markdown, StringComparison.Ordinal);
    }

    [Fact]
    public async Task NoSetpointSeenRecommendsNothingUntilOneArrives()
    {
        await using var harness = await ConnectAsync(Manifest().Build());
        await SpeedAsync(harness, 1900.0); // above the limit, but relative to what?
        Assert.Empty(Recommendations(harness));
        await ArmAsync(harness, 1000.0);
        await SpeedAsync(harness, 1900.0); // the next sample above the limit recommends

        Assert.Equal([950.0], Proposed(harness));
    }

    [Fact]
    public async Task UsesTheLatestSetpoint()
    {
        await using var harness = await ConnectAsync(Manifest().Build());
        await ArmAsync(harness, 1600.0);
        await SpeedAsync(harness, 1900.0, 1700.0); // out, then back in band
        await harness.AdvanceTimeAsync(Cooldown + TimeSpan.FromSeconds(1), Ct);
        await ArmAsync(harness, 1000.0); // the operator moved the setpoint meanwhile
        await SpeedAsync(harness, 1900.0);

        Assert.Equal([1520.0, 950.0], Proposed(harness));
    }

    [Fact]
    public async Task TheReductionIsTheAssetsParameter()
    {
        await using var harness = await ConnectAsync(Manifest(("speed_reduction_percent", 10.0)).Build());
        await ArmAsync(harness, CurrentSetpoint);
        await SpeedAsync(harness, 1900.0);

        Assert.Equal([1440.0], Proposed(harness));
    }

    [Fact]
    public async Task ClosedLoopAutoAccepts()
    {
        await using var harness = await ConnectAsync(Manifest(("closed_loop", true)).Build());
        await ArmAsync(harness, CurrentSetpoint);
        await SpeedAsync(harness, 1900.0);

        Assert.True(Assert.Single(Recommendations(harness)).AutoAccepted);
    }

    [Fact]
    public async Task OnePerExcursion()
    {
        await using var harness = await ConnectAsync(Manifest().Build());
        await ArmAsync(harness, CurrentSetpoint);
        await SpeedAsync(harness, 1900.0, 1950.0, 1700.0); // out, still out, back below 1800 - 50
        await harness.AdvanceTimeAsync(Cooldown + TimeSpan.FromSeconds(1), Ct);
        await SpeedAsync(harness, 1900.0); // a new excursion after the cooldown

        Assert.Equal(2, Recommendations(harness).Count);
    }

    [Fact]
    public async Task ChatterInsideTheHysteresisBandRaisesOnce()
    {
        await using var harness = await ConnectAsync(Manifest().Build());
        await ArmAsync(harness, CurrentSetpoint);
        await SpeedAsync(harness, 1810.0, 1790.0, 1810.0, 1760.0, 1810.0); // never below 1750

        Assert.Single(Recommendations(harness));
    }

    [Fact]
    public async Task ANewExcursionWithinTheCooldownWaits()
    {
        await using var harness = await ConnectAsync(Manifest().Build());
        await ArmAsync(harness, CurrentSetpoint);
        await SpeedAsync(harness, 1900.0, 1700.0);
        await harness.AdvanceTimeAsync(Cooldown / 2, Ct);
        await SpeedAsync(harness, 1900.0); // back out, but only half the cooldown has passed
        Assert.Single(Recommendations(harness));
        await harness.AdvanceTimeAsync(Cooldown, Ct);
        await SpeedAsync(harness, 1900.0); // still out, the cooldown is over: raise

        Assert.Equal(2, Recommendations(harness).Count);
    }

    [Fact]
    public async Task RecommendsAgainAfterTheExpirationWhileStillHigh()
    {
        await using var harness = await ConnectAsync(Manifest().Build());
        await ArmAsync(harness, CurrentSetpoint);
        await SpeedAsync(harness, 1900.0);
        await harness.AdvanceTimeAsync(App.Expiration / 2, Ct);
        await SpeedAsync(harness, 1900.0); // still open: nothing new
        Assert.Single(Recommendations(harness));
        await harness.AdvanceTimeAsync(App.Expiration, Ct);
        await SpeedAsync(harness, 1900.0); // expired, still too fast: raise again

        Assert.Equal(2, Recommendations(harness).Count);
    }

    [Fact]
    public async Task InBandAndAtTheLimitRecommendNothing()
    {
        await using var harness = await ConnectAsync(Manifest().Build());
        await ArmAsync(harness, CurrentSetpoint);
        await SpeedAsync(harness, 1000.0, 1800.0); // the limit itself: > not >=

        Assert.Empty(Recommendations(harness));
    }

    [Fact]
    public async Task TwoAssetsRecommendIndependently()
    {
        var other = "motor-01-b"; // named after the first asset, so renaming motor-01 renames both
        await using var harness = await ConnectAsync(Manifest().AddAsset(other, Parameters()).Build());
        await PublishAsync(harness, "motor-01", "speed_setpoint", 1600.0);
        await PublishAsync(harness, other, "speed_setpoint", 1000.0);
        await PublishAsync(harness, "motor-01", "motor_speed", 1900.0); // motor-01 out of band
        await PublishAsync(harness, other, "motor_speed", 1000.0); // the other one fine

        Assert.Equal([new AssetKrn("motor-01")], Recommendations(harness).Select(r => r.Resource));
        Assert.Equal([1520.0], Proposed(harness)); // motor-01's own setpoint
    }
}
