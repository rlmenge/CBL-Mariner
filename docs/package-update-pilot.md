# Azure Linux 4.0 package update pilot

The pilot lets a maintainer type a component name into one fork workflow. The
component's `update.toml` opts it in. Scripts prepare and build the candidate;
for kernel updates, Copilot uses the finalized patch and build evidence to request
a draft PR. [Draft PR #63](https://github.com/rlmenge/CBL-Mariner/pull/63) is the
working example of the kernel flow, not a validation of the newer generic path.

## Code flow

```mermaid
flowchart TD
    dispatch["Manual dispatch: component name"] --> recipe{"Checked-in update.toml?"}
    recipe -->|Missing or invalid| reject["Stop before RPM builds"]
    recipe -->|Valid| kind{"Kernel recipe?"}
    kind -->|Yes| kernel["Prepare kernel and kernel-headers together"]
    kind -->|No| local["Update one local spec and its source pin"]
    kernel --> candidate["Refresh locks, re-render, validate targets, emit patch and matrix"]
    local --> candidate
    candidate -->|"No newer eligible tag"| noop["No build or draft"]
    candidate -->|Candidate| build["Verify candidate tree; build each target with build-component.sh"]
    build -->|"Recognized kernel config failure"| retry["Propose repair and rebuild once with the same script"]
    retry -->|Record outcome| finalize["Finalize kernel patch and build evidence"]
    build -->|Kernel builds complete| finalize
    finalize -->|"Results support a draft"| draft["Request one fork draft; mark blocked if a qualifying retry failed"]
    finalize -->|"Required evidence missing"| stop["No draft"]
    build -->|"Other component"| artifact["Review candidate artifact and matrix job results; no automatic PR"]
```

- **Workflow:** [code-improvement.md](../.github/workflows/code-improvement.md)
  is the source; GitHub Actions runs the compiled
  [code-improvement.lock.yml](../.github/workflows/code-improvement.lock.yml).
- **Kernel:** [update.toml](../base/comps/kernel/update.toml) and the
  [kernel update helpers](../scripts/ci/kernel/update/) handle the paired bump,
  required x86_64 and Arm64 jobs, and the optional Kconfig retry. Headers do not retry.
- **Other local specs (work in progress):**
  [prepare_local_update.py](../scripts/ci/components/prepare_local_update.py)
  handles numeric GitHub tags in the current major version and a matching
  versioned source pin. See the [recipe example](../scripts/ci/components/README.md#local-spec-update-recipes).
  Generated sources and manual release calculations still need a maintainer.
- **Shared build:** [build-component.sh](../scripts/ci/components/build-component.sh)
  builds one component at a time using pinned `azldev` and Mock in CI. The
  workflow checks that the expected binary RPM was produced on each target.

## How it is tested

| Test | What it verifies |
| --- | --- |
| [Kconfig parser tests](../scripts/ci/kernel/update/tests/test_repair_kernel_config.py) | Recognize x86_64 unsupported symbols and Arm64 tristate mismatches with hosted RPM footers. Unexpected diagnostics still prevent a retry. |
| [Kernel matrix tests](../scripts/ci/kernel/update/tests/test_kernel_build_matrix.py) | Schedule both components on both native architectures, fail on a missing target, and enable retries only for eligible kernel jobs. |
| [Non-kernel fixture](../scripts/ci/components/tests/test_prepare_local_update.py) | Uses real Git with stubbed upstream and `azldev` calls. Checks tag ordering, rejection of a moved tag, the spec/source update, and whether applying the patch reproduces the recorded candidate tree. It does not build an RPM. |
| Local build smoke check | The shared wrapper produced an x86_64 `kernel-headers` RPM in an isolated checkout. It was not installed or runtime-tested. |
| Fork Actions | Exercises candidate preparation, native RPM builds, and (where eligible) the retry and draft handoff. No kernel boot test or RPM publication. |

Run the focused Python tests from the repository root:

```bash
mkdir -p base/build/work/scratch
python3 -m pytest \
  --basetemp base/build/work/scratch/local-update-mvp-pytest \
  scripts/ci/kernel/update/tests \
  scripts/ci/components/tests/test_prepare_local_update.py
```

## Timeline (UTC)

| Date | Milestone |
| --- | --- |
| Nov 21, 2026 | [Kernel pilot run](https://github.com/rlmenge/CBL-Mariner/actions/runs/44925139723) updated `6.18.62.1` to `6.18.64.1`. Both headers builds and both kernel rebuilds passed. It opened [draft PR #63](https://github.com/rlmenge/CBL-Mariner/pull/63) against `rlmenge/4.0/kernel-full-build-test` at 19:01 UTC. The Arm64 `CONFIG_ACPI_TAD` proposal remains marked for maintainer review. |
| Nov 22, 2026 | [Package recipe branch run](https://github.com/rlmenge/CBL-Mariner/actions/runs/44968833396) hit an x86_64 Kconfig parser refusal and did not publish a draft. |
| Nov 30, 2026 | [Shared-wrapper run](https://github.com/rlmenge/CBL-Mariner/actions/runs/46482679847) prepared the candidate and passed both headers builds. Both kernel jobs stopped before retry when hosted RPM headings confused the parser. No draft was opened. |
| Nov 30, 2026 | [Selector negative test](https://github.com/rlmenge/CBL-Mariner/actions/runs/46485880378/job/142087699302) intentionally submitted `kernel-headers`. The recipe guard rejected it before any builds, which was the expected result: `kernel` is the recipe for both packages. |
| Nov 30, 2026 | The working tree adds the RPM footer fix and the generic local-spec path. The local fixture and kernel helper tests passed; the updated flow has not yet been demonstrated in a hosted run. |

**Remaining MVP proof:** On the updated fork branch, dispatch `component=kernel`
and verify that it produces a reviewable draft with all four RPM outcomes and
any Kconfig retry results. Then run one real non-kernel recipe and confirm its
candidate patch and matrix builds. PR #63 proves the earlier kernel path, not
either of these remaining checks.
