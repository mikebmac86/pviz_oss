# kotlinparser_cli

Standalone Kotlin parser CLI for PViz.

## Build

```bash
./gradlew installDist
```

On Windows:

```powershell
.\gradlew.bat installDist
```

## Run

```bash
build/install/kotlinparser_cli/bin/kotlinparser_cli path/to/File.kt
```

Output is JSON on stdout.

## MVP scope

This parser extracts source-level structural facts only:

- package name
- imports, aliases, wildcard imports
- top-level classes
- top-level interfaces
- top-level objects
- top-level enums
- top-level functions
- type aliases
- annotations, best effort
- LOC estimate
- parse status / problems

It does not perform Gradle classpath resolution, compiler semantic analysis, DI graph reconstruction, generated-code discovery, or JVM runtime modeling.

## Tests

Fixture unit tests (JUnit 5 + kotlin.test) live in `src/test/kotlin`: each writes a small Kotlin
source to a temp file, runs `KotlinExtractor.parseFile` and asserts on the model (call sites and
their arguments, receiver bindings, scope markers in `refs_call`, annotation facts, declarations).
`installDist` does not compile or run them.

There is no JVM toolchain on the dev host; run them in the product's toolchain image. The tree is
mounted read-only and the build happens in a copy inside the container, so no `build/`, `.gradle/`
or `.kotlin/` output is left behind; the named volume caches Gradle's dependencies between runs
(Git Bash, from the repository root):

```bash
export MSYS_NO_PATHCONV=1
docker run --rm \
  -v "$(pwd -W)/backend/pviz_engine/tools/kotlinparser_cli:/src:ro" \
  -v pviz-kt-gradle:/home/gradle/.gradle \
  gradle:9.1.0-jdk17@sha256:ea24a69916fbe8840f85a0a7df253cd3c3d821adda1f6023ee10dcbe471c85d5 \
  bash -c 'cp -r /src /tmp/w && cd /tmp/w && gradle --no-daemon --console=plain test'
```

With a local JDK 17 and Gradle, `gradle test` in this directory does the same.
