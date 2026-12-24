#!/usr/bin/env bash
# Collects the translatable texts into the template and merges it into the translations.
# Only the template, which git ignores, has line numbers; the translations change only with the texts.
set -euo pipefail
cd "$(dirname "$0")/.."
ID=io.github.erenseymen.android-tv-remote

xgettext --from-code=UTF-8 --package-name="TV Remote" \
  --msgid-bugs-address=https://github.com/erenseymen/android-tv-remote/issues \
  --keyword=N_ --add-comments=Translators --no-wrap --sort-by-file \
  --output=po/$ID.pot --files-from=po/POTFILES

template_without_lines() { msgcat --no-wrap --no-location po/$ID.pot; }

while read -r lang; do
  if [[ -f po/$lang.po ]]; then
    template_without_lines | msgmerge --quiet --update --backup=none --no-wrap "po/$lang.po" -
  else
    template_without_lines | msginit --no-translator --no-wrap --locale="$lang" --input=- --output="po/$lang.po"
  fi
  msgfmt --check --statistics --output=/dev/null "po/$lang.po"
done < po/LINGUAS
