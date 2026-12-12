# ARK-39 Framework support request draft

Withdrawn on 2026-12-12. Two automatic SK-5 runs demonstrate production capture and sandbox reset with BetterBattle and ArkPie. Both roots were forcibly stopped and both SDK children exited with an access violation; lossless exit remains unverified and the overall coexistence verdict is no-go. See the current section in [the player test guide](native-pc-player-test-guide.md) and `acceptance/local_runtime/evidence/ark39-m1-coexistence-20261212.json`. No upstream issue or message was sent. The following dated text is retained only as the original 2026-12-10 investigation and control record, not the current capability conclusion.

We need a supported ordinary startup path for a fixed CN PC 2.8.01 client, connected to an owned loopback test service through its normal SDK flow. The product observer is the packaged ArkPie from ArkDPS rc.58; its DLL preloaded successfully before the client consumed local login/sync and requested Home. We have no real battle coexistence go.

The failure reproduced with ArkFramework 1.0.0, source commit `a2ae65f37282c9ba2d64b759ce918ecaa82be87d`. After those business events, the unmodified release loader's remote-thread method returned `entry_did_not_complete`, phase 0, module 0, thread exit `0xDEADC0DE`. This value is an observation, not an established anti-cheat diagnosis. Another ordering loaded Framework before SDK, then failed to load the SDK component. Historical window-hook and SDK endpoint failures are preserved separately; an unexecuted method is not counted as a Framework failure.

To separate a general loader/dependency failure from the game-specific boundary, we built only the official `ArkFrameworkHost` target and its declared dependencies from verified source. All 4218 canonical Git blobs matched the commit's tree. We then copied the original release loader, root DLLs and three plugin DLLs unchanged into two fresh directories, adding only the locally built Host. We did not copy locally rebuilt ArkImGui or damage_meter into either test directory.

Both ordinary-user controls passed exactly once:

| Method | Official result | Phase | Host | Exit |
| --- | --- | --- | --- | --- |
| remote-thread | self_test_rendered_and_exited | 4 | PID30624, born UTC2026-12-10 16:24:42.6507115 | 0 after 12.953 s |
| window-hook | self_test_rendered_and_exited | 2 | PID24748, born UTC2026-12-10 16:25:18.9696412 | 0 after 12.967 s |

The logs show the core running and all three plugins loading and unloading. BetterBattle correctly waited for missing IL2CPP exports in this non-game Host. Its synthetic damage meter output and rendered frame do not validate BetterBattle battle control or production ArkPie events.

## Minimal control reproduction

The release ZIP omits `ArkFrameworkHost.exe`. A missing-Host self-test is not a valid negative control. Fetch the source archive for the exact commit, verify ZIP CRC and canonical Git blobs against tree `838f0fb383243dfa2f3eb64a29b72ba54bfb2ddb`, then use the existing Windows x64 MSVC/CMake toolchain:

```powershell
# Point $cmake to the installed cmake.exe (3.29.5-msvc4 in this run).
& $cmake -S $source -B $build -G 'Visual Studio 17 2022' -A x64 -DBUILD_TESTING=OFF `
  '-DCMAKE_CXX_FLAGS=/DWIN32 /D_WINDOWS /W3 /GR /EHsc /utf-8'
& $cmake --build $build --config Release --target ArkFrameworkHost --parallel 2
```

In fresh control directories, stage the exact released `ArkFrameworkLoader.exe`, root DLLs and plugin DLLs, plus only `$build/dist/ArkFrameworkHost.exe`. Do not include stale battle JSON, status/cache files or the optional WebView application. Use one method per directory and wait for the owned Host to auto-close:

```powershell
.\ArkFrameworkLoader.exe --self-test --method remote-thread --timeout-seconds 25 --report report.json
.\ArkFrameworkLoader.exe --self-test --method window-hook --timeout-seconds 25 --report report.json
```

The commands above describe the two separate directories; they are not instructions to repeat completed controls. `acceptance/local_runtime/observe_framework_self_test.ps1` retains each fixture's birth/image and refuses a second attempt in the same method directory. The exact compiler, actual archive/Host bytes, source-file hashes and raw reports are in `acceptance/local_runtime/evidence/ark39-loader-control-20261210.json`. The older game evidence remains in `ark39-m1-coexistence-20261210.json` alongside it.

## Requested normal startup and diagnostic support

1. Confirm whether this exact client/SDK stage is supported by the ordinary loader and document the supported startup sequence. The only public upstream release observed is 1.0.0; we cannot assume a newer compatible package exists.
2. Provide a bounded diagnostic patch around the existing normal loader/start entry: distinguish entry not reached, ordinary library load failure, start-export failure and target exit. Preserve the original thread result, last meaningful Win32 error, process birth/image and last completed phase. Keep missing/unknown results explicit.
3. Include the official Host or its reproducible build instructions and fingerprints with future diagnostic packages. Document MSVC UTF-8 source handling so a codepage build failure is not mistaken for runtime incompatibility.

We are not requesting manual mapping, security/ACE changes, driver/service changes, a generic executor or a success-state workaround. If a supported startup sequence cannot be provided for the frozen material, the project needs an explicit choice about changing that material. A new supported configuration or diagnostic patch should first pass its ordinary Host control; only then should one bounded fresh game experiment test the original deployment/hit objective. Unchanged game combinations will not be rerun.

The current game coexistence result remains **no-go**. Control success, report acceptance or this ticket reaching Done must not grant ARK-41 actual execution capability without an applicable-version real positive go. Normal game terminal handling, reset, duplicate events, damage_meter comparison and M2 isolation remain unverified.
