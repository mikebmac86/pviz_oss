# csharpextract.Tests

xUnit fixture tests for the C# extractor helper (`backend/pviz_engine/tools/csharpextract`). Each test class
writes small C# sources (and project files where needed) to a temporary repository, runs the helper through its
real entry point (`Program.Main --request REQUEST.json --out FACTS.json`) and asserts on the
`pviz.lang_facts@v1` JSON it writes: HTTP `args` / `arg_values` (UrlText), framework `args` / `type_args` /
route-group `context`, types and bases, methods, calls and `receiver_kind`, syntax-only mode and the CLI protocol.

The helper's `Program.cs` is compiled into this test assembly (`<Compile Include=...>`, `GenerateProgramFile=false`)
instead of referencing `csharpextract.csproj`, so all build output stays in this directory and nothing is written
under `backend/`. Package versions are pinned and `packages.lock.json` is committed (restore runs in locked mode);
Roslyn is `Microsoft.CodeAnalysis.CSharp` 4.12.0, as in the helper.

The development build has no `refs/` directory next to it, so the helper resolves against the test host's
framework assemblies (`reference_assemblies` > 0, `aspnetcore_reference_assemblies` = 0): ASP.NET Core calls
are unresolved here and the framework tests only rely on what the helper reads from the syntax.

## Run

From the repository root, in the product toolchain image (Git Bash on Windows; on Linux/macOS use `"$PWD"`
instead of `"$(pwd -W)"` and drop the `MSYS_NO_PATHCONV` export):

```sh
export MSYS_NO_PATHCONV=1
docker run --rm -v "$(pwd -W):/repo" -v pviz-cs-nuget:/root/.nuget/packages \
  -w /repo/tests/helpers/csharpextract.Tests \
  mcr.microsoft.com/dotnet/sdk:8.0@sha256:6ba9644da07bb5b560a402acec9ca38711a0762969f1b61da261df5c9f6f85da \
  sh -c "dotnet restore --locked-mode && dotnet test --no-restore"
```

After changing a package version, regenerate the lock file with `dotnet restore --force-evaluate` (same image)
and commit it.

## Line coverage

`coverlet.collector` (6.0.2, pinned in the lock file) measures the helper's lines. The helper is compiled into
the test assembly, which coverlet leaves out by default, so the run must include it; count only `Program.cs`
in the Cobertura file it writes (the rest is the tests themselves):

```sh
docker run --rm -v "$(pwd -W):/repo" -v pviz-cs-nuget:/root/.nuget/packages \
  -w /repo/tests/helpers/csharpextract.Tests \
  mcr.microsoft.com/dotnet/sdk:8.0@sha256:6ba9644da07bb5b560a402acec9ca38711a0762969f1b61da261df5c9f6f85da \
  sh -c "dotnet restore --locked-mode && dotnet test --no-restore --collect:'XPlat Code Coverage' \
    --results-directory obj/coverage -- \
    DataCollectionRunSettings.DataCollectors.DataCollector.Configuration.IncludeTestAssembly=true"
```

2026-12-02: 95.0% of the 977 lines of `Program.cs` under the 84 tests.
