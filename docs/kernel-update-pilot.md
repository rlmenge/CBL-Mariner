# Azure Linux 4.0 kernel update pilot

To exercise the verification checks on the fork, run:

```bash
gh workflow run kernel-update-pilot.lock.yml -R rlmenge/CBL-Mariner \
  --ref rlmenge/4.0/kernel-update-replay-6.18.66.2
```

If a newer eligible tag exists, the workflow prepares one paired update and
builds `kernel` and `kernel-headers` on native x86_64 and Arm64 with the same
[build script](../scripts/ci/components/build-component.sh). A recognized
kernel config failure can trigger one retry per architecture. For unset options,
the retry uses Kconfig's generated values as proposals for maintainer review.
For each newly unset symbol, the draft cites an upstream Kconfig commit
verified between the two kernel pins, or says `No upstream commit verified`.
The workflow can open a draft against the fork replay branch; it never publishes RPMs or
boot-tests them. Each build checks the RPM header for the expected name,
version, and architecture. Before opening a draft, the publisher checks that
the outgoing patch and any Git bundle reproduce the finalized candidate tree.
No eligible tag means no builds or draft.

Review the source pin and checksum, the four build outcomes, and any proposed
Kconfig changes. The [earlier hosted run](https://github.com/rlmenge/CBL-Mariner/actions/runs/46739240328)
and [its draft](https://github.com/rlmenge/CBL-Mariner/pull/64) show the expected
handoff on the fork, not validation of the upstream workflow.

Edit [the workflow source](../.github/workflows/kernel-update-pilot.md) and run
`gh aw compile kernel-update-pilot` to regenerate the workflow lock.
