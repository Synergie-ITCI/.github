# Prints deploy=true unless the push is positively documentation-only.
# Any doubt (not a push, no usable base, git error, empty diff) means deploy=true.
set -u
deploy=true
before="${BEFORE_SHA:-}"; after="${AFTER_SHA:-}"; event="${EVENT_NAME:-}"
if [ "$event" = "push" ] && [ -n "$before" ] && [ -n "$after" ] \
   && ! printf '%s' "$before" | grep -Eq '^0+$' \
   && git cat-file -e "${before}^{commit}" 2>/dev/null && git cat-file -e "${after}^{commit}" 2>/dev/null; then
  if files="$(git diff --name-only --no-renames "$before" "$after" 2>/dev/null)" && [ -n "$files" ]; then
    if ! printf '%s\n' "$files" | grep -Evq '^(AGENTS\.md|CLAUDE\.md|docs/.*)$'; then
      deploy=false
    fi
  fi
fi
echo "deploy=$deploy"
