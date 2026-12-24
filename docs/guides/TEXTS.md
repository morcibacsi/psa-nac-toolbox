# Your own texts in the NAC's interface

The **Texts** app shows your own words in place of the NAC's, for example your own
names for the three scents of the air freshener. A new text shows everywhere the NAC
uses the old one. The NAC's own language files are never changed.

## Change a text

You need the NAC manager on a PC, connected to the NAC over SSH.

1. Open **Tasks → Apps & updates → Texts → Edit texts**.
2. Search for a text as you see it on the NAC's screen. The list says in how many
   places it is used. Choose it, type the new one and press **Change**.
   - **In every language** changes the same places in all languages. It is meant for
     names. Without it, only the language chosen at the top changes.
   - **Only in some of the places** lets you pick them.
   - `⏎` stands for a new line.
3. **Scent names…** has the three scents together, in every language.
4. Tick **Switched on** and press **Put on the NAC**. One language takes about half a
   minute, all 31 up to about 4 minutes over Wi-Fi.
5. Restart the NAC. The interface reads its texts only as it starts.

**My changes** lists what you changed. **Undo this change** takes one back. Press
**Put on the NAC** again afterwards.

The list is kept on the NAC, so you can continue from another PC. The switch is also on
the NAC settings page. It is off by default, and a change of it shows after the next
restart too.

## Warnings

You can go on in spite of them:

- **Longer than the original**: the end may be cut off.
- **%1 is missing**: the NAC puts a value there, such as a name or a distance.
- **Emoji** may show as an empty box.

## What can't be changed

Text in pictures, a few words written into the screens themselves (such as "AUTO"), and
everything that isn't the interface's own: songs, contacts, street names, Android Auto.

## If something is wrong

The NAC goes back to its own texts by itself, from its next start, when

- its firmware changed: open **Edit texts** and put your changes on it again. A text
  the new firmware doesn't have is listed as *not in this firmware*;
- a file is missing or damaged;
- the interface wasn't seen running after three starts in a row with your texts.
  Switching Texts off and on tries again.

The reason is shown in **Edit texts** and in the app's settings task.

**Before a firmware update**, switch Texts off and restart the NAC. An update with
Texts switched on has not been tried.

**Remove Texts** in the manager deletes everything, your changes too. Removing the app
with a USB stick leaves your changes and the small start-up step on the NAC. They do
nothing without the app, and **Remove Texts** still deletes them.

How it works: [nac/apps/texts/README.md](../../nac/apps/texts/README.md).
