# ROBCO TERMLINK

A Fallout-style RobCo terminal for the Linux text console. It's a set of small
Python programs that turn a plain Linux console (Ctrl+Alt+F1, no desktop) into a
green-phosphor terminal with a boot sequence, a main menu and a suite of tools
and games. The graphical desktop is still one menu option away.

> ## ⚠️ Use at your own risk
>
> This is a hobby project. It has **only been tested on my own laptop**, running
> **Linux Mint** (Ubuntu 24.04 base) on the text console. I have no idea how it
> behaves on other hardware, other distros or other terminals.
>
> The installer copies files into your home folder, and it can change your
> `~/.zprofile` (see [What the installer changes](#what-the-installer-changes)).
> Some screens can run system commands for you: updates, reboot and shutdown,
> Wi-Fi changes, deleting files and backups with rsync. **Read the code before
> you run it, back up your files, and don't blame me if something breaks.**
> No warranty of any kind.

## Features

**The terminal**
- **Boot sequence:** a RobCo boot screen with a typing effect, then the main menu.
- **Main menu:** an ISPF-style "Option ===>" menu with six layouts (grouped, tabs, classic, compact, grid and minimal).
- **Themes:** green, amber, white and about 40 other phosphor colours, or your own hex colour. Choose the border style, brightness, a night dimming mode, scanlines and progress bar styles.
- **Lock screen and screensaver:** an idle lock that needs your password, and screensavers including rain.
- **Key sounds:** typewriter, "Model M" clicks and more, played through a single audio stream (needs PulseAudio or PipeWire tools).
- **Settings:** every option is in one 3151-style setup screen.

**Tools**
- **Files:** browse, view, edit, delete and send files to the trash. Image and PDF preview are optional.
- **Editor:** a text and code editor with syntax shading.
- **Code:** an editor plus a real terminal pane. F9 compiles and runs C, C++, Python and bash. F11/F12 jump between errors. It has built-in C, C++, Python and bash cheat sheets (Ctrl+B).
- **Small tools:** Notes, a calculator with a paper tape, a personal log book, and a system log viewer.
- **System:** a system monitor, a Wi-Fi manager (NetworkManager), system updates with a progress bar, and backup to a drive with rsync.

**Games**
- **Hack:** the word-guessing terminal hacking game.
- **NetNavigator:** a 1997-style web browser for a pretend internet, with dial-up, search, guestbooks, downloads and animated "GIFs". You can write your own sites in real HTML in `~/my-web/`.

## Requirements

- **Linux** with **Python 3.8 or newer** (it uses only the standard library, including curses).
- A terminal of at least **80×24** characters. It's designed for the Linux text console (`TERM=linux`), and it mostly works in terminal emulators too.
- **Optional** packages that unlock more features. On Debian, Ubuntu or Mint:

| Package | Needed for |
|---|---|
| `python3-pyte` | the terminal pane in the Code screen |
| `build-essential` | compiling C/C++ in the Code screen |
| `pulseaudio-utils` (or `alsa-utils`) | key sounds |
| `network-manager` | the Network (Wi-Fi) screen |
| `rsync` | Backup |
| `htop` | the external monitor option |
| `fbi`, `chafa`, `poppler-utils` | image and PDF preview in Files |
| `trash-cli` | sending files to the trash instead of deleting them |
| `xinit` | starting the desktop from the menu (`startx`) |
| `gpm` | mouse clicks on the text console |

```
sudo apt install python3-pyte build-essential pulseaudio-utils rsync trash-cli
```

Each screen tells you if something it needs is missing.

## Installation

1. Download or clone this repository and go into the folder with the `.py` files:
   ```
   git clone https://github.com/Tystr12/RobcoTerminal.git
   cd <this-repo>
   ```
   If you have a release zip instead:
   ```
   unzip robco-terminal-v24.zip -d ~/projects
   cd ~/projects/robco
   ```
2. Run the installer:
   ```
   bash install-robco-screens.sh
   ```
3. Start it:
   ```
   python3 ~/robco-boot.py; python3 ~/robco-main.py
   ```
   Or just `python3 ~/robco-main.py` to skip the boot sequence.

It looks best on the real text console. Press **Ctrl+Alt+F2** (or F3 to F6), log in, and run the command above. **Ctrl+Alt+F7** (or F1 on some systems) usually gets you back to the desktop.

### Start it automatically at login (optional)

To have ROBCO start whenever you log in on a text console, add this to the end of your shell's login file. That's `~/.zprofile` for zsh or `~/.bash_profile` for bash:

```
if [ "$(tty)" = "/dev/tty2" ]; then
  python3 ~/robco-boot.py; python3 ~/robco-main.py
fi
```

Change `tty2` to the console you want. Leaving the menu with F3 drops you back to the normal shell.

### Updating

Download the new version and run `bash install-robco-screens.sh` again. Your settings in `~/.config/robco/` and your own web pages in `~/my-web/` are kept.

## What the installer changes

- It copies the `robco-*.py` files and `robco_ui.py` into your **home folder** (`~/`).
- It copies the cheat sheets to `~/robco-guides/` and the NetNavigator sites to `~/robco-web/`. Both are replaced on every install.
- It creates `~/my-web/` with an example home page. Existing files there are **never** overwritten.
- If it finds an old `~/ibm-menu.sh` setup (from my own laptop), it patches that file and `~/.zprofile` so the menu starts at login, and keeps `.bak` backups. On a fresh system it leaves `~/.zprofile` alone.

Settings are stored in `~/.config/robco/`.

## Uninstall

```
rm -f ~/robco-*.py ~/robco_ui.py
rm -rf ~/robco-guides ~/robco-web ~/.config/robco
```

Delete `~/my-web` too if you don't want your NetNavigator pages. If the installer changed `~/.zprofile`, restore it from `~/.zprofile.bak`.

## Keys you'll want first

- **Main menu:** type an option and press Enter, or use Up/Down and Enter. **F1** is help, and **F3** logs off or goes back.
- **Most screens:** **F3** or **Q** exits, and **F1** shows help.
- **Settings:** option **0** in the main menu.

## Credits

Inspired by the RobCo terminals in the *Fallout* games. This is a fan project and isn't affiliated with or endorsed by Bethesda Softworks. *Fallout*, *RobCo* and *Vault-Tec* are trademarks of their owners.
