# edit-video

A skill for Claude Code and Codex. Give it any video or screen recording and say what you want, the way you would tell a person:

```
/edit-video demo.mov take out the pauses and the part where I start again, and say it in Spanish, but keep the phone call as it is
/edit-video IMG_4471.mov make this vertical with captions, keep my voice
/edit-video three clips, a logo and a song: a 12 second teaser, end on the logo
```

It can cut, reorder and join recordings, remove filler words and failed takes, replace a voice with a computer voice or another language while other parts keep their real sound, zoom, frame and label things, hide private details, and add titles, captions, music and pictures. The recordings are only read.

## How it works

```
look + listen  →  plan.json  →  build  →  check
```

1. **It watches and listens.** One picture a second on sheets that the agent opens, every word with its time, and everything written on the screen with its place.
2. **It writes the new video down as a list of clips:** from where to where, which sound, which words, what to show closer, what to cover. There is no code for a kind of video, so whatever fits into such a list can be done. For the rest, a clip takes any ffmpeg filter.
3. **It builds that list** with ffmpeg. Change one clip, and only that one is made again.
4. **It checks the result:** the length, black and silent parts, words that should not be readable any more, and pictures of every cut.

On a Mac with macOS 26 or later, hearing and reading use what the system has built in: no download, and 8½ minutes of speech in under 4 seconds on an M6. Beside a pause, words start and end within 0.05 seconds of the real sound, so cuts fall where nobody speaks.

## Needs

- Claude Code or Codex, [uv](https://docs.astral.sh/uv/), and `ffmpeg` (on a Mac: `brew install uv ffmpeg`). I use ffmpeg 9.1; much older versions lack what it needs.
- For hearing and reading with the Mac itself: macOS 26 or later and Swift, which comes with Xcode or its command line tools. Without them it uses [mlx_whisper](https://pypi.org/project/mlx-whisper/) or [whisper](https://pypi.org/project/openai-whisper/) if one is installed, and the agent reads the screen from the pictures.
- A voice only if you want new words: the Mac's own voices, the natural voice [Kokoro](https://huggingface.co/hexgrad/Kokoro-82M) on Macs with an Apple chip, or any program of yours, which the agent then runs itself. Kokoro fetches about 1 GB the first time; the agent asks you before that.

## Install

```bash
git clone https://github.com/Behzadfarooq/edit-video ~/.claude/skills/edit-video
mkdir -p ~/.agents/skills && ln -s ~/.claude/skills/edit-video ~/.agents/skills/   # also use it from Codex
```

With Codex only, clone it to `~/.agents/skills/edit-video` instead. Then type `/edit-video` (Claude Code) or `$edit-video` (Codex), your video, and what you want.

**In Codex it asks you once** to let `uv run …/edit.py` run outside the sandbox, because the Mac's hearing, reading and voices are blocked inside. Say yes and "don't ask again" for that command. What you allow with it: this one program reads files, runs ffmpeg and the Mac's voices, and writes new videos and its own working files. It starts no command that a plan or an agent hands to it, refuses the ffmpeg filters that could, and never replaces a file it did not make.

How the agent works and everything a plan can hold is in [SKILL.md](SKILL.md). Tests: `uv run test_edit.py` in this folder; they make their own small videos.

## What it does not do

- **It cannot hear or see like you.** The agent checks the words by transcribing the new video, and the pictures by looking at some of them. How a voice sounds, and whether a joke still works, is yours to judge. Watch the result once before you send it.
- **It cannot take a mix apart.** If two voices are on one sound track, a part is kept or dropped as a whole.
- **It is no guarantee for private things.** It searches the writing on screen and covers what it finds, but what flashes by between two pictures, a face or a badge can be missed.
- **It does not make people say what they did not say,** and does not copy a person's voice.
- It is new. Tried so far on macOS with made-up videos, whole jobs in both Claude Code and Codex. Linux should work with Whisper, but I have not tried it. If a real recording trips it up, please open an issue.

## What leaves your computer

- **What stays:** the recordings and the new video. The program sends nothing; it only downloads Pillow, and a voice or a language if you use one.
- **What goes to the model provider** (Anthropic for Claude Code, OpenAI for Codex, under your plan's terms): the transcript, the writing on screen and every sheet the agent opens. They show everything that was on your screen, also what is covered later. Do not use it on a recording you may not share with that provider.
