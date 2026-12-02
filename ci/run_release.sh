#!/usr/bin/env bash
# Runs the release pipeline for every release definition of ONE environment (Azure DevOps).
#   run-release.sh <plan|apply> <Test|Prod>
# Environment (all optional):  DEFINITION    handle only this definition (a manual run)
#                              ARTIFACT_DIR  where reports go (default ./reports); the pipeline publishes it
#                              LOG_DIR       also keep a copy of every log in this folder (self-hosted agents)
# plan : runs every definition, then fails if any failed or needs a decision (exit 1 = error, 2 = needs a decision)
# apply: stops at the first failing definition (a later release may depend on an earlier one)
# Sets the step output variable "has" (true/false) so the Apply job can be skipped when there is nothing to do.
set -uo pipefail
mode="${1:?plan or apply}"
envname="${2:?Test or Prod}"
case "$mode" in plan|apply) ;; *) echo "ERROR: mode must be plan or apply" >&2; exit 1 ;; esac
case "$envname" in Test|Prod) ;; *) echo "ERROR: the environment must be Test or Prod, but it is '$envname'" >&2; exit 1 ;; esac
cd "$(dirname "$0")/.."                                   # the repository root
out="${ARTIFACT_DIR:-reports}"
mkdir -p "$out"
out="$(cd "$out" && pwd)"

if ! listing=$(python3 ci/discover.py --env "$envname"); then
  echo "##vso[task.logissue type=error]could not work out which release definitions to handle"
  exit 1
fi
files=()
[ -n "$listing" ] && mapfile -t files <<<"$listing"
if [ "${#files[@]}" -eq 0 ]; then
  echo "No $envname release definitions to handle: nothing to do."
  echo "##vso[task.setvariable variable=has;isOutput=true]false"
  exit 0
fi
echo "##vso[task.setvariable variable=has;isOutput=true]true"
[ -n "${LOG_DIR:-}" ] && mkdir -p "$LOG_DIR"

status=0
for f in "${files[@]}"; do
  name="$(basename "$f")"
  log="$out/$mode-$name.txt"
  echo "=================== $mode $f"
  echo "# $(date -u +%FT%TZ) ${mode^^} $f commit=${BUILD_SOURCEVERSION:-?} requested-by=${BUILD_REQUESTEDFOR:-?} build=${BUILD_BUILDID:-?}" | tee "$log"
  if conv_err=$(python3 tools/mf_to_manifest.py "$f" 2>&1 >"$out/$name.manifest.yml"); then
    python3 tools/pipeline.py "$out/$name.manifest.yml" "--$mode" --report "$out/$mode-$name.json" 2>&1 | tee -a "$log"
    rc=${PIPESTATUS[0]}
  else
    echo "$conv_err" | tee -a "$log"
    rc=1
  fi
  { echo "### ${mode^} \`$f\` (exit code $rc)"; echo '```'; cat "$log"; echo '```'; } > "$out/summary-$mode-$name.md"
  echo "##vso[task.uploadsummary]$out/summary-$mode-$name.md"
  [ -n "${LOG_DIR:-}" ] && cp -f "$log" "$LOG_DIR/$(date -u +%Y%m%dT%H%M%SZ)_build${BUILD_BUILDID:-0}_${mode}_$name.log"
  if [ "$rc" -ne 0 ]; then
    status=$rc
    echo "##vso[task.logissue type=error]$f: exit code $rc (1 = error, 2 = needs a decision)"
    [ "$mode" = apply ] && break
  fi
done
exit "$status"
