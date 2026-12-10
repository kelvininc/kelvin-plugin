# Two stages: the first publishes the app with the .NET SDK; the second runs it
# on the chiseled .NET runtime image (Ubuntu with only what .NET needs: no
# shell, no package manager, a non-root user), framework-dependent, so any
# NuGet package the app adds works without being trim-safe. About 100 MB.
#
# `kelvin app build` builds this file from the app folder, which is the whole
# Docker context (.dockerignore keeps bin/, obj/ and tests/ out).
# The SDK stage runs on the builder's own platform, also for an image of another
# one (`kelvin app build --multiarch`): the .NET SDK does not run under
# emulation. A framework-dependent publish is the same on every architecture.
FROM --platform=$BUILDPLATFORM mcr.microsoft.com/dotnet/sdk:10.0 AS build
WORKDIR /src
COPY . .
# The cache mount keeps NuGet's downloads between builds on the same machine;
# nothing of it is in the image.
RUN --mount=type=cache,target=/root/.nuget/packages \
    dotnet publish src/App/App.csproj -c Release -o /app -p:UseAppHost=false

FROM mcr.microsoft.com/dotnet/runtime:10.0-noble-chiseled
# The chiseled image has no time zone database: a schedule in a zone
# (Schedule.InZone) needs it. It has no ICU either, hence
# InvariantGlobalization in Directory.Build.props.
COPY --from=build /usr/share/zoneinfo /usr/share/zoneinfo
COPY --from=build /app /app
# Exec form, so the app is PID 1 and receives SIGTERM: it closes in order and
# exits with 0.
ENTRYPOINT ["dotnet", "/app/App.dll"]
