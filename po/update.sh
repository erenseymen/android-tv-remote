#!/usr/bin/env bash
# Collects the translatable texts into the template and merges it into the translations.
set -euo pipefail
cd "$(dirname "$0")/.."
ID=io.github.erenseymen.android-tv-remote

xgettext --from-code=UTF-8 --package-name="TV Remote" \
  --msgid-bugs-address=https://github.com/erenseymen/android-tv-remote/issues \
  --keyword=N_ --add-comments=Translators --no-wrap --sort-by-file \
  --output=po/$ID.pot --files-from=po/POTFILES

while read -r lang; do
  if [[ -f po/$lang.po ]]; then
    msgmerge --quiet --update --backup=none --no-wrap "po/$lang.po" po/$ID.pot
  else
    msginit --no-translator --no-wrap --locale="$lang" --input=po/$ID.pot --output="po/$lang.po"
  fi
  msgfmt --check --statistics --output=/dev/null "po/$lang.po"
done < po/LINGUAS
