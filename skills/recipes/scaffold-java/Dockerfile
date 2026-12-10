# Two stages: the first builds the app with the Maven wrapper and assembles a
# runtime with only the JDK modules the app needs (under /opt/jre: the build
# image's own JDK lives under /opt/java); the second is a distroless image (no
# shell, no package manager, a nonroot user) with that runtime and the app's
# jars. About 67 MB.
#
# `kelvin app build` builds this file from the app folder, which is the whole
# Docker context (.dockerignore keeps target/ out, nothing else).
FROM eclipse-temurin:25-jdk AS build
# The wrapper verifies the checksum of the Maven distribution it downloads,
# which it can only do with the .zip, so it needs unzip (the image has neither
# unzip, curl nor wget). One layer, before the sources, shared by every build.
RUN apt-get update \
 && apt-get install -y --no-install-recommends unzip \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /src
COPY . .
# The cache mount keeps Maven's downloads (the distribution, the plugins, the
# dependencies) between builds on the same machine; nothing of it is in the
# image. java.xml is in the module list because Jackson 3 needs it and jdeps
# misses it; jdk.httpserver and java.net.http are the health probes and the
# leader election; jdk.unsupported is Jackson's sun.misc.Unsafe.
RUN --mount=type=cache,target=/root/.m2 \
    ./mvnw -B -q package -DskipTests \
 && jlink --add-modules java.base,java.xml,java.logging,java.net.http,jdk.httpserver,jdk.unsupported \
          --strip-debug --no-header-files --no-man-pages --compress zip-6 --output /opt/jre

FROM gcr.io/distroless/base-nossl-debian13:nonroot
COPY --from=build /opt/jre /opt/jre
COPY --from=build /src/target/app/ /app/
# Exec form, so Java is PID 1 and receives SIGTERM: the app closes in order and
# the JVM exits with 143. The class path is the two directories, not the jar's
# manifest, so a dependency whose file name differs from the manifest's entry
# (a snapshot) still loads. The default heap is a quarter of the container's
# memory limit; three quarters leaves room for the JVM's own structures.
ENTRYPOINT ["/opt/jre/bin/java", "-XX:MaxRAMPercentage=75", "-cp", "/app/*:/app/lib/*", "kelvin.app.Main"]

# Alternative for apps whose extra libraries jlink cannot trace (a missing JDK
# module shows up at runtime as a NoClassDefFoundError): the full Java 25
# runtime from distroless, no jlink step needed in the build stage above.
#
# FROM gcr.io/distroless/java25-debian13:nonroot
# COPY --from=build /src/target/app/ /app/
# ENTRYPOINT ["java", "-XX:MaxRAMPercentage=75", "-cp", "/app/*:/app/lib/*", "kelvin.app.Main"]
