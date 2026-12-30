# iphone-tidy

![Before: scattered apps and folders. After: daily apps and eight clear folders](docs/card.png)

**[See it move](https://allenjosephaj.com/iphone-tidy)**

Reorganise your iPhone Home Screen from your computer, over a USB cable. No jailbreak, and nothing to install on the phone.

It turns your Home Screen into a text file. You, or an AI agent like Claude Code, move the lines around, and it writes the new layout back in one go. My phone went from 5 pages and 26 folders to 2 pages and 13 folders.

## You need
- An iPhone and a USB cable
- [uv](https://docs.astral.sh/uv/getting-started/installation/), which fetches Python and everything else

Tested on one setup so far: an iPhone 14 Pro on iOS 26.6.2 with a Mac. Other iPhones may work. iPads, Windows and Linux are untested. [Tell us how it went on yours](https://github.com/AllenAJ/iphone-tidy/issues/new/choose).

## Use it with Claude Code
```bash
git clone https://github.com/AllenAJ/iphone-tidy
cd iphone-tidy
claude
```
Plug in your iPhone, unlock it, and say: **"Tidy my iPhone."** The steps and safety rules are in [CLAUDE.md](CLAUDE.md).

Your app list becomes part of that conversation, so the AI service you use will see which apps you have. To avoid that, edit the file yourself.

Using another coding assistant? Paste [PROMPT.md](PROMPT.md) into it.

## Use it by hand
```bash
uv run iphone_tidy.py backup    # save an exact copy first
uv run iphone_tidy.py export    # writes layout.json
uv run iphone_tidy.py check     # after editing: finds mistakes, changes nothing
uv run iphone_tidy.py apply     # backs up, writes, checks the result
uv run iphone_tidy.py restore backups/<file>.plist
```

`layout.json` looks like this:
```json
{
  "dock": ["Phone <com.apple.mobilephone>"],
  "pages": [
    [
      "Notes <com.apple.mobilenotes>",
      { "folder": "Travel", "apps": ["Maps <com.apple.Maps>", "Weather <com.apple.weather>"] }
    ]
  ]
}
```
Move lines wherever you like, but keep every app exactly once and leave the part in `< >` alone.

## What keeps it safe
- `apply` refuses to run if an app is missing, listed twice, or a page is too full.
- It saves a backup before every change.
- It reads the layout back afterwards. If an icon is missing or out of place, it puts the old layout back.
- It only moves icons. It has no code to delete apps or their data.

It still changes your phone using an interface Apple doesn't document, so have a recent iCloud backup, and use it at your own risk.

## Good to know
- iOS may add apps that were only in your App Library, such as Safari, to the last page. The tool tells you when that happens.
- It can't see Screen Time, so it doesn't know which apps you use most.
- `layout.json` and `backups/` list every app you have. Git ignores them here. Don't share them.

## Tests
```bash
uv run --with pytest --with pymobiledevice3==11.84.0 pytest
```
They use a pretend phone, so nothing needs to be plugged in.

## Made by
[Allen Joseph](https://allenjosephaj.com). I build small, useful apps and post about them on X: [@allenjosephaj](https://x.com/allenjosephaj). If this tidied your phone, a star helps other people find it, and you can [buy me a coffee](https://buymeacoffee.com/allenjosephaj).

## Credits and licence
All the hard work of talking to the iPhone is done by [pymobiledevice3](https://github.com/doronz88/pymobiledevice3). This project is GPL-3.0-or-later, see [LICENSE](LICENSE). Inspired by [CleanYourTV](https://github.com/Gathin23/cleanyourtv). App names and icons on the website and share image belong to their owners and are only examples. Not affiliated with Apple or any of them.
