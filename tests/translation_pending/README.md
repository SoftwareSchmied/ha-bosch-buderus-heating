# Translations pending for the work packages

A work package adds its new texts in German and English only: keys in
`strings.json`, `translations/en.json` and `translations/de.json`, and
built texts next to the code (`localize`, contract `names` and `texts`).
The other languages follow in one translation step at the end.

Until then each package lists what may still be missing in the other
languages in its own file `P<nn>.json` (`P01.json` to `P99.json`; the
earlier RRC packages used `W<n>.json`):

```json
{
  "package": "P08",
  "keys": ["entity.binary_sensor.holiday_active.name"],
  "texts": ["Holiday dates only on this controller"]
}
```

- `package`: the file name without `.json`.
- `keys`: flattened keys of `strings.json` (dots between the levels), or
  `dialogs.<dialog>.<key>` for a text of a dialog in `i18n/*.json`.
- `texts`: English source texts of built texts (the keys of `i18n/*.json`).

`tests/test_translations.py` lets these keys and texts be missing in the
other languages and leaves them out of the order check. Another test makes
sure every listed key and text exists in the source and is listed only once
across all files. Each package owns only its own file; the translation step
translates the entries and deletes the files. Texts added while the packages
are merged go into `M.json`.

To merge the translation files of two packages, use the JSON deep merge
instead of a text merge:

```
python scripts/merge_translation_keys.py --git-conflict custom_components/bosch_buderus_heating/strings.json
```
