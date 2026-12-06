# Dice Dash Party

An accessible party board game for Linux (NixOS), written in Python with GTK 3.
Race around the Sunny Boardwalk, collect coins, buy stars and battle in quick
minigames after every round. The player with the most stars wins.

Made for **blind and sighted players** alike.

## Features

- 1 to 4 players at one computer (hot seat), with easy, normal or hard computer players
- 32-space board: blue, red, event, item and shop spaces, plus a star that moves
- 5 items: Double Dice, Triple Dice, Star Warp, Coin Magnet and Swap Bell
- 8 surprise events: seagull, ice cream truck, dolphin ride, whirlwind, charity day, treasure, street magician and sea wind
- 5 minigames that you play by sound and keyboard: Quick Draw, Mash Mania, Echo Notes, Beep Counter and High or Low
- Final Frenzy in the last 3 rounds, and optional bonus stars
- **Lots of sound effects** (over 60): dice, footsteps, coins, stars, a different sound for each event and item, crowd cheers, round gongs, the Final Frenzy alarm, a shop bell, minigame jingles and musical notes

## Accessibility

- Every action has a key command and a button
- Everything is spoken aloud with a built-in voice (espeak-ng) and shown as text, so screen readers such as Orca can read it too
- Explore the board one space at a time with the arrow keys
- Quick info keys: W (star), S (scores), T (turn), P (players), M (my items)
- Large text (F7), high contrast (F8), adjustable voice speed (F5/F6) and game speed (F9)
- Press F1 or H in the game for the full help

## Build and run (NixOS)

```sh
nix-build            # builds into ./result
./result/bin/dice-dash-party
```

Development shell: `nix-shell`, then `python3 dice_dash_party.py`.
Rules test (3,000 computer games): `nix-shell --run "python3 test_logic.py"`.

## License

Copyright (C) 2026 carol. Licensed under the GNU Affero General Public License,
version 3 or later (AGPL-3.0). See [LICENSE](LICENSE).

## Voices

The desktop app can speak with any English voice in Speech Dispatcher (such as OpenEVV and RHVoice) or
with classic eSpeak. Choose one in the "Voice for all my apps" list. Your choice works in all the apps.

## Android

The Android app is in `mobile/`. Build it with `cd mobile/android && nix-shell sdk.nix --run ./build.sh`.
Keep `mobile/android/release.keystore` and its password file safe. They are not in git, and updates must be signed with the same key.
