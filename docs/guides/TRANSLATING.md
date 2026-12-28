# Translating the NAC Toolbox

The **NAC Toolbox** page is in English, Hungarian, Polish and Russian. It follows the
language set on the NAC (on a phone, the phone's), and stays in English when there is no
translation for it. **Settings → Language of this page** chooses another one.

A translation is one text file. To improve one, or to add your language, you don't need
a NAC or any programming.

## Improve a translation

The files are in `nac/apps/appserver/share/appserver/`: `lang-hu.json`, `lang-pl.json`,
`lang-ru.json`. Each line has the English text and its translation:

```json
"Swipe volume": "Hangerő húzással",
```

Change only the right side, on GitHub with the pencil button or in an editor that saves
UTF-8, and open a pull request.

- **`{n}`, `{app}` and the like** are filled in by the page. Keep them as they are; they
  can move within the sentence.
- **Square brackets** hold the forms for numbers, in the order given below:
  `"{n} files": ["{n} plik", "{n} pliki", "{n} plików"]`.
- **An empty translation** (`""`) shows the English text.
- **Keep it short,** above all for buttons and the home page's tiles: the smallest NAC
  screen is 800 pixels wide.
- Names such as Android Auto, NAC, USB and Bluetooth stay as they are.

## Add a language

You need this repository and Node.js. `uk` (Ukrainian) is the example; use your
language's two-letter code, as the NAC has it (`de`, `fr`, `cs`, ...).

1. Make the file with all the texts, still empty:

   ```
   cd nac/webapp
   npm install
   npm run lang -- uk
   ```

2. Fill in `nac/apps/appserver/share/appserver/lang-uk.json`. It needn't be complete.
3. Add the code in two places:
   - `nac/apps/appserver/share/appserver/settings`: the `LANGUAGE` line, `auto|en|hu|pl|ru|uk`
     (it takes 16 choices);
   - `nac/apps/appserver/app.toml`: `"share/appserver/lang-uk.json",` in `files`.
4. Look at `nac/webapp/src/i18n.js`: `NAMES` has the languages' own names, and `pluralForm`
   the rule for numbers. Languages without a rule there have two forms: one, and more than one.
5. Check it: `npm run lang` lists what is missing or wrong, and `npm test` and
   `python -m pytest manager/tests/test_page_languages.py` must pass.

The order of the forms for numbers:

| Language | Forms |
|---|---|
| Polish | 1 · 2–4, 22–24, ... · 0, 5–21, 25, ... |
| Russian, Ukrainian, ... | 1, 21, 31, ... · 2–4, 22–24, ... · 0, 5–20, 25, ... |
| Hungarian | one form is enough |
| others | 1 · all other numbers |

The NAC leaves out letters its fonts don't have. Latin and Cyrillic letters are fine; for
another script, say so in the pull request, so it can be checked first.

## What stays in English

The update log, and messages that come from the NAC's system or the bridge. The
manager on the PC and the bridge's web app aren't translated.

## For developers

- Write texts in the page as `t('...')`, with a number as `tn(n, '{n} file', '{n} files')`,
  and as `N('...')` where a text is only stored and translated later.
- Texts that nac-appserver or an app's `settings` file sends (labels, status rows,
  errors) are listed in `nac/webapp/src/serverTexts.js`.
- After changing texts run `npm run lang -- hu`, `pl` and `ru`: new texts are added empty,
  unused ones removed. `npm test` fails on unused ones, and only names the missing.
- nac-appserver sends the file as the answer to `GET language.json`; the page's 128 KiB
  limit doesn't apply to it, but one file can have at most 65,000 characters.
