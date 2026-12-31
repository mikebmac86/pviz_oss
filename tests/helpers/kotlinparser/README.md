# Kotlin helper line coverage

Line coverage of the Kotlin helper (`backend/pviz_engine/tools/kotlinparser_cli`) under its fixture tests
(`src/test/kotlin`), with Gradle's JaCoCo plugin (JaCoCo 0.8.12) applied by `jacoco.init.gradle` from outside,
so the helper's build file (an engine file) is unchanged. Same image and cache volume as the helper's README
(Git Bash, from the repository root):

```bash
export MSYS_NO_PATHCONV=1
docker run --rm \
  -v "$(pwd -W)/backend/pviz_engine/tools/kotlinparser_cli:/src:ro" \
  -v "$(pwd -W)/tests/helpers/kotlinparser:/cov:ro" \
  -v pviz-kt-gradle:/home/gradle/.gradle \
  gradle:9.1.0-jdk17@sha256:ea24a69916fbe8840f85a0a7df253cd3c3d821adda1f6023ee10dcbe471c85d5 \
  bash -c 'cp -r /src /tmp/w && cd /tmp/w && gradle --no-daemon --console=plain --init-script /cov/jacoco.init.gradle test'
```

It prints `PVIZ_KOTLIN_LINE_COVERAGE`. 2026-12-02: 75.0% of 2,758 lines under the 72 tests.
