using Kelvin.Sdk;
using Kelvin.Sdk.Testing;
using Microsoft.Extensions.Logging.Abstractions;
using Xunit;

namespace Kelvin.App.Tests;

public sealed class AppTests
{
    private readonly List<string> _written = []; // what the writer was asked to apply

    private static CancellationToken Ct => TestContext.Current.CancellationToken;

    private static Dictionary<string, ParameterValue> Limits(double low, double high) =>
        new() { ["min_setpoint"] = low, ["max_setpoint"] = high };

    /// <summary>FromAppYaml declares valve_setpoint as a control change input: the SDK routes it to OnControlChange.</summary>
    private static ManifestBuilder Manifest() =>
        ManifestBuilder.FromAppYaml("app.yaml").AddAsset("valve-01", Limits(0.0, 100.0));

    private static async Task<KelvinAppTest> ConnectAsync(RuntimeManifest manifest, App.SetpointWriter writer)
    {
        var harness = new KelvinAppTest(app => App.Configure(app, NullLogger.Instance, writer), manifest);
        await harness.ConnectAsync(Ct);
        return harness;
    }

    private Task<KelvinAppTest> ConnectAsync(RuntimeManifest manifest) =>
        ConnectAsync(manifest, (asset, value, _) =>
        {
            _written.Add(FormattableString.Invariant($"{asset}={value}"));
            return Task.CompletedTask;
        });

    /// <summary>A setpoint as the platform delivers it: a plain value on the datastream, the change's id as the trace id.</summary>
    private static NumberData Setpoint(Guid changeId, string asset, double value) =>
        new(new AssetDatastreamKrn(asset, "valve_setpoint"), value) { TraceId = changeId.ToString() };

    /// <summary>Publishes setpoints, then lets every handler finish before the test asserts.</summary>
    private static async Task PublishAsync(KelvinAppTest harness, params DataMessage[] setpoints)
    {
        harness.Publish(setpoints);
        await harness.RunUntilIdleAsync(cancellationToken: Ct);
    }

    private static IReadOnlyList<ControlChangeAck> Acks(KelvinAppTest harness) =>
        harness.GetOutputs(Filter.OfType<ControlChangeAck>());

    private static IEnumerable<ControlChangeState> States(KelvinAppTest harness) => Acks(harness).Select(a => a.State);

    [Fact]
    public async Task InRangeIsWrittenAppliedAndMirrored()
    {
        var changeId = Guid.NewGuid();
        await using var harness = await ConnectAsync(Manifest().Build());
        await PublishAsync(harness, Setpoint(changeId, "valve-01", 55.0));

        var ack = Assert.Single(Acks(harness));
        Assert.Equal(ControlChangeState.Applied, ack.State);
        Assert.Equal("applied", ack.StatusMessage);
        Assert.Equal(changeId, ack.ControlChangeId); // the platform matches the ack to its change
        Assert.Equal(new AssetDatastreamKrn("valve-01", "valve_setpoint"), ack.Resource);
        Assert.Equal(["valve-01=55"], _written);
        Assert.Equal([55.0], harness.GetNumbers("valve_position"));
    }

    /// <summary>A trace id that is not a UUID: still written, acknowledged without a change id, and mirrored.</summary>
    [Fact]
    public async Task ATraceIdThatIsNotAUuidStillGetsItsAcknowledgement()
    {
        await using var harness = await ConnectAsync(Manifest().Build());
        await PublishAsync(harness, new NumberData(new AssetDatastreamKrn("valve-01", "valve_setpoint"), 55.0) { TraceId = "not-a-uuid" });

        var ack = Assert.Single(Acks(harness));
        Assert.Equal(ControlChangeState.Applied, ack.State);
        Assert.Null(ack.ControlChangeId);
        Assert.Equal(["valve-01=55"], _written);
        Assert.Equal([55.0], harness.GetNumbers("valve_position"));
    }

    [Fact]
    public async Task OutOfRangeIsRejectedAndNotWritten()
    {
        await using var harness = await ConnectAsync(Manifest().Build());
        await PublishAsync(harness, Setpoint(Guid.NewGuid(), "valve-01", 150.0), Setpoint(Guid.NewGuid(), "valve-01", -1.0));

        Assert.Equal([ControlChangeState.Rejected, ControlChangeState.Rejected], States(harness));
        Assert.Equal("150 outside [0, 100]", Acks(harness)[0].StatusMessage);
        Assert.Empty(_written);
        Assert.Empty(harness.GetNumbers("valve_position"));
    }

    [Fact]
    public async Task TheLimitsThemselvesAreInside()
    {
        await using var harness = await ConnectAsync(Manifest().Build());
        await PublishAsync(harness, Setpoint(Guid.NewGuid(), "valve-01", 0.0), Setpoint(Guid.NewGuid(), "valve-01", 100.0));

        Assert.Equal([ControlChangeState.Applied, ControlChangeState.Applied], States(harness));
        Assert.Equal([0.0, 100.0], harness.GetNumbers("valve_position"));
    }

    [Fact]
    public async Task AFailedWriteIsAcknowledgedAsFailed()
    {
        App.SetpointWriter broken = (_, _, _) => throw new HttpRequestException("PLC unreachable");
        await using var harness = await ConnectAsync(Manifest().Build(), broken);
        await PublishAsync(harness, Setpoint(Guid.NewGuid(), "valve-01", 55.0));

        Assert.Equal([ControlChangeState.Failed], States(harness));
        Assert.Equal("write failed: PLC unreachable", Acks(harness)[0].StatusMessage);
        Assert.Empty(harness.GetNumbers("valve_position"));
    }

    [Fact]
    public async Task EachAssetHasItsOwnLimits()
    {
        var other = "valve-01-b"; // named after the first asset, so renaming valve-01 renames both
        await using var harness = await ConnectAsync(Manifest().AddAsset(other, Limits(10.0, 50.0)).Build());
        await PublishAsync(
            harness,
            Setpoint(Guid.NewGuid(), "valve-01", 70.0),
            Setpoint(Guid.NewGuid(), other, 70.0), // above its 50
            Setpoint(Guid.NewGuid(), other, 5.0), // below its 10
            Setpoint(Guid.NewGuid(), other, 30.0));

        Assert.Equal(
            [ControlChangeState.Applied, ControlChangeState.Rejected, ControlChangeState.Rejected, ControlChangeState.Applied],
            States(harness));
        Assert.Equal(["valve-01=70", $"{other}=30"], _written);
        Assert.Equal([70.0, 30.0], harness.GetNumbers("valve_position"));
    }

    [Fact]
    public async Task AValueThatIsNotANumberIsRejected()
    {
        await using var harness = await ConnectAsync(Manifest().Build());
        await PublishAsync(harness, new StringData(new AssetDatastreamKrn("valve-01", "valve_setpoint"), "open"));

        Assert.Equal([ControlChangeState.Rejected], States(harness));
        Assert.Equal("not a number", Acks(harness)[0].StatusMessage);
    }
}
