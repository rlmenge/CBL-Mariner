# Azure Linux 4.0 kernel update pilot

This replay runs on the `rlmenge/CBL-Mariner` fork from the historical
`6.18.62.1` baseline to exercise a real kernel update. Run:

```bash
gh workflow run kernel-update-pilot.lock.yml -R rlmenge/CBL-Mariner \
  --ref rlmenge/4.0/kernel-update-pilot-replay
```

If a newer eligible tag exists, the workflow prepares one paired update and
builds `kernel` and `kernel-headers` on native x86_64 and Arm64 with the same
[build script](../scripts/ci/components/build-component.sh). A recognized
kernel config failure can trigger one retry per architecture. The workflow can
open a draft against the fork's pilot branch; it never publishes RPMs or
boot-tests them. No eligible tag means no builds or draft.

Review the source pin and checksum, the four build outcomes, and any proposed
Kconfig changes. The [earlier hosted run](https://github.com/rlmenge/CBL-Mariner/actions/runs/46739240328)
and [its draft](https://github.com/rlmenge/CBL-Mariner/pull/64) show the expected
handoff on the experiment branch, not validation of this branch.

Edit [the workflow source](../.github/workflows/kernel-update-pilot.md) and run
`gh aw compile kernel-update-pilot` to regenerate the workflow lock.
