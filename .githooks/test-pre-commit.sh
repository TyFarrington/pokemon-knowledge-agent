#!/usr/bin/env bash
# Tests .githooks/pre-commit in a throwaway repo. Fake keys are built at runtime, so nothing
# key-shaped is ever committed here. Run: bash .githooks/test-pre-commit.sh (CI runs it too).
set -uo pipefail
hook="$(cd "$(dirname "$0")" && pwd)/pre-commit"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
cd "$tmp" && git init -q && git config user.email t@example.invalid && git config user.name t

fake_key="sk-ant-api03-$(printf 'Q%.0s' $(seq 1 40))"
test_key="sk-ant-test-0123456789abcdefWXYZ"
failures=0

check() { # name, expected exit code, then the file to stage and its content (after any setup)
  local name="$1" want="$2" file="$3" content="$4"
  mkdir -p "$(dirname "$file")"
  printf '%s\n' "$content" > "$file" && git add -f "$file"
  bash "$hook" >/dev/null 2>"$tmp.err"; local got=$?
  if [[ "$got" != "$want" ]]; then echo "FAIL $name: exit $got, want $want"; failures=$((failures + 1)); else echo "ok   $name"; fi
  if grep -q "QQQQQQQQ" "$tmp.err"; then echo "FAIL $name: printed the key unmasked"; failures=$((failures + 1)); fi
  git rm -rqf --cached . >/dev/null 2>&1; rm -rf ./* ./.env* ./.gitattributes ./.githooks
}

check "clean file passes"                       0 a.py "x = 1"
check "test key passes"                         0 a.py "x = \"$test_key\""
check "real-shaped key is caught"               1 a.py "x = \"$fake_key\""
check "real key next to a test key is caught"   1 a.py "x = \"$test_key\"; y = \"$fake_key\""
check "env file is caught"                      1 .env "X=1"
check ".env.example is allowed"                 0 .env.example "X="
check "key inside the hook's own file is caught" 1 .githooks/pre-commit "# $fake_key"
printf '*.py -diff\n' > .gitattributes && git add .gitattributes
check "key hidden by a .gitattributes -diff line is caught" 1 a.py "x = \"$fake_key\""

exit $failures
