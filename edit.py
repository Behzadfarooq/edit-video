# /// script
# requires-python = ">=3.9"
# dependencies = ["pillow"]
# ///
"""edit.py: looks at recordings, and makes a new video from a plan. The recordings are only read.

uv run edit.py look <recording> <folder> [--every 1] [--from 0] [--to <end>]   its facts, sheets of pictures with their times, and the writing on screen
uv run edit.py listen <recording> <folder> [--language en-US] [--names "…"]    every word with its time, and where it is quiet
uv run edit.py plan <plan.json>                                               the new timeline, and what is left out
uv run edit.py build <plan.json> [--clip 3-5]                                 the new video, or only these clips as preview.mp4
uv run edit.py check <plan.json>                                              what may be wrong with it, and pictures of every cut

The plan is described in SKILL.md. Everything made on the way is in parts/ beside the plan and is used again while its clip
stays the same.
"""
import argparse, contextlib, functools, glob, hashlib, io, json, math, os, re, shlex, shutil, subprocess, sys, tempfile, unicodedata
from fractions import Fraction
from PIL import Image, ImageChops, ImageDraw, ImageFont

RATE = 48000   # samples of sound per second
OUTSIDE = "macOS 26 with Swift can do it; in a sandbox it is blocked, so run this outside of it."
MADE = "made by edit-video"   # stands in every video it makes, so that it never replaces another one
with open(__file__, encoding="utf-8") as f:
    MYSELF = f.read()   # clips made by another version of this program are made again
BOLD = ("/System/Library/Fonts/Supplemental/Arial Bold.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")
FONTS = ("/System/Library/Fonts/Supplemental/Arial Unicode.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")   # these know more scripts
KEYS = {
    "the plan": {"out", "clips", "size", "fps", "background", "font", "quality", "voice", "loudness", "captions", "sounds", "private"},
    "a clip": {"from", "in", "out", "seconds", "speed", "sound", "track", "say", "speech", "say_at", "voice", "view", "over", "dissolve", "vf", "af", "note"},
    "an item of over": {"text", "image", "box", "cover", "from", "to", "at", "size", "width", "font", "color", "back", "fill", "fade", "in", "label", "line"},
    "captions": {"file", "at", "size", "width", "font", "color", "back"},
    "an item of sounds": {"file", "at", "in", "out", "gain", "fade_in", "fade_out", "loop"},
}


# ---------- small things
def ffmpeg(*args, **more):
    done = subprocess.run(["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-y", *map(str, args)], capture_output=True, **more)
    if done.returncode:
        sys.exit("ffmpeg could not do this:\n%s\n%s" % (" ".join(map(str, args)), done.stderr.decode(errors="replace")[-1500:]))
    return done.stdout


def said_by_ffmpeg(*args):
    """What ffmpeg reports about a file: loudness, black or still pictures, silence."""
    return subprocess.run(["ffmpeg", "-hide_banner", "-nostdin", "-nostats", *map(str, args), "-f", "null", "-"], capture_output=True, text=True, errors="replace").stderr


def seconds(time):
    """90, "90", "1:30" and "0:01:30.0" are all a minute and a half."""
    total = 0.0
    for part in str(time).split(":"):
        total = total * 60 + float(part)
    return total


def clock(time, digits=1):
    time = round(time, digits)
    rest = "%0*.*f" % (digits + 3, digits, time % 60)
    return "%d:%02d:%s" % (time // 3600, time // 60 % 60, rest) if time >= 3600 else "%d:%s" % (time // 60, rest)


def digest(*things):
    return hashlib.sha1(json.dumps(things, sort_keys=True, default=str).encode()).hexdigest()[:12]


def colour(name):
    return re.fullmatch(r"#[0-9a-fA-F]{6}([0-9a-fA-F]{2})?", str(name)) is not None


@functools.lru_cache(None)
def facts(path):
    found = subprocess.run(["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", path], capture_output=True, text=True)
    if found.returncode:
        sys.exit("Not a file ffmpeg can read: %s\n%s" % (path, found.stderr.strip()))
    d = json.loads(found.stdout)
    video = [s for s in d["streams"] if s["codec_type"] == "video" and not s.get("disposition", {}).get("attached_pic")]
    still = "image2" in d["format"]["format_name"] or d["format"]["format_name"].endswith("_pipe")
    return {"hdr": bool(video) and video[0].get("color_transfer") in ("smpte2084", "arib-std-b67"),
            "length": 0 if still else float(d["format"].get("duration", 0)), "start": float(d["format"].get("start_time", 0) or 0),
            "video": video[0] if video else None, "sound": [s for s in d["streams"] if s["codec_type"] == "audio"], "still": still}


def colours(path):
    """What makes the colours of a recording the usual ones, those of HD video."""
    video = facts(path)["video"]
    if facts(path)["hdr"]:   # as phones record; shown as it is, it looks grey
        return "scale=out_primaries=bt709:out_transfer=bt709:out_color_matrix=bt709:out_range=tv,"
    if video.get("color_space", "unknown") == "unknown" and video["height"] >= 720 and video.get("pix_fmt", "").startswith("yuv"):   # not said, and ffmpeg would take it for old television
        return "setparams=colorspace=bt709:color_primaries=bt709:color_trc=bt709,"
    return ""


@functools.lru_cache(None)
def size_of(path, vf=""):
    """Width and height as they are shown: turned the right way, and after the clip's own filters."""
    return Image.open(io.BytesIO(ffmpeg("-i", path, *(["-vf", vf] if vf else []), "-frames:v", 1, "-f", "image2pipe", "-c:v", "png", "-"))).size


def mac(*args, **more):
    """Runs mac.swift, which is made into a program at its first use. None where that is not possible: another system, an older macOS, no Swift."""
    source = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mac.swift")
    if sys.platform != "darwin" or not shutil.which("swiftc"):
        return None
    with open(source, encoding="utf-8") as f:
        program = os.path.expanduser("~/.cache/edit-video/mac-" + digest(f.read()))
    if not os.path.exists(program):
        os.makedirs(os.path.dirname(program), exist_ok=True)
        with tempfile.TemporaryDirectory(dir=os.path.dirname(program)) as made:
            if subprocess.run(["swiftc", "-O", "-parse-as-library", source, "-o", made + "/mac"], capture_output=True).returncode:
                return None
            os.replace(made + "/mac", program)
    return subprocess.run([program, *args], capture_output=True, text=True, **more)


# ---------- pictures to look at
def sheet(pictures, path, across=4):
    """Pictures with their labels on one sheet."""
    w, h = (max(p.size[i] for _, p in pictures) for i in (0, 1))
    page = Image.new("RGB", (across * (w + 6), -(-len(pictures) // across) * (h + 28)), "white")
    for i, (label, picture) in enumerate(pictures):
        x, y = i % across * (w + 6), i // across * (h + 28)
        page.paste(picture, (x, y + 24))
        ImageDraw.Draw(page).text((x + 4, y + 1), label, fill="#c00000", font=ImageFont.load_default(18))
    if os.path.exists(path) and not mine(path):
        sys.exit("%s is in the way, and it was not made here. Choose another folder." % path)
    page.save(path, quality=88, comment=MADE)


def mine(path):
    """Whether a sheet or a video was made by this program: they carry a mark. Everything else belongs to somebody."""
    if path.endswith(".jpg"):
        with contextlib.suppress(OSError), Image.open(path) as f:
            return f.info.get("comment") == MADE.encode()
        return False
    tags = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format_tags=comment", "-of", "default=nk=1:nw=1", path], capture_output=True, text=True, errors="replace").stdout
    return tags.strip() == MADE


def clear(name):
    """Removes the sheets of an earlier run."""
    for old in glob.glob(glob.escape(name).replace("%s", "[0-9][0-9][0-9]")):
        if mine(old):
            os.remove(old)


def look(path, folder, every, start, end, size=480):
    known = facts(path)
    os.makedirs(folder, exist_ok=True)
    video = known["video"]
    if known["still"]:
        print("a still picture, %dx%d%s: open it as it is" % (*size_of(path), ", parts of it transparent" if Image.open(path).convert("RGBA").getextrema()[3][0] < 255 else ""))
        return
    print("length %s (%.2f s)" % (clock(known["length"]), known["length"]))
    if video:
        print("picture %dx%d, %.2f a second%s" % (*size_of(path), Fraction(video["avg_frame_rate"]) if video["avg_frame_rate"] != "0/0" else 0,
              ", HDR, which the new video will not be" if known["hdr"] else ""))
    for i, s in enumerate(known["sound"]):
        print("sound track %d: %s, %s channel(s), %s Hz %s" % (i, s["codec_name"], s["channels"], s["sample_rate"], s.get("tags", {}).get("title", "")))
    if not known["sound"]:
        print("no sound")
    if not video:
        return
    end = min(end or known["length"], known["length"])
    wide, high = size_of(path)
    name = os.path.join(folder, "%s" + ("-from-" + "%g" % start if start else ""))
    clear(name % "sheet" + "-%s.jpg")
    across = max(1, 1920 // size)
    many = across * across   # on one sheet
    kept, last, sheets, writing, trouble = [], None, 0, [], ""
    times = [start + i * every for i in range(max(1, math.ceil((end - start) / every - 1e-6)))]
    for part in range(0, len(times), 240):
        with tempfile.TemporaryDirectory(dir=folder) as taken:
            some = times[part:part + 240]
            ffmpeg("-copyts", "-noaccurate_seek", "-ss", some[0], "-i", path, "-an", "-vf", colours(path) + "tpad=stop_mode=clone:stop_duration=%s,settb=1/720000,setpts=PTS-%.6f/TB,fps=1/%s:start_time=0:round=up,scale=out_color_matrix=bt601:out_range=pc,format=yuvj420p" % (2 * every, some[0] + known["start"], every),
                   "-fps_mode", "passthrough", "-frames:v", len(some), "-q:v", 2, taken + "/%03d.jpg")
            new = []
            for time, shot in zip(some, sorted(os.listdir(taken))):
                picture = Image.open(os.path.join(taken, shot)).convert("RGB")
                if last is None or ImageChops.difference(picture, last).convert("L").point(lambda v: 255 if v > 24 else 0).getbbox():   # else nothing has moved
                    new.append((time, os.path.join(taken, shot)))
                    last = picture.copy()
                    picture.thumbnail((size, size))
                    kept.append((clock(time, 1 if every >= .5 else 2), picture))
            read = mac("read", input="".join(p + "\n" for _, p in new))
            if read is not None and read.returncode:
                trouble = " (%s)" % (read.stderr.strip().splitlines() or ["no reason given"])[-1][:200]
            elif read is not None:
                writing.append((new, [line.split("\t", 5) for line in read.stdout.splitlines()]))
        while len(kept) >= many or kept and part + 240 >= len(times):
            sheets += 1
            sheet(kept[:many], name % "sheet" + "-%03d.jpg" % sheets, across)
            kept = kept[many:]
    print("%d sheet(s) in %s; a picture that looks like the one before it is left out" % (sheets, folder))
    if os.path.exists(name % "writing" + ".tsv"):
        with open(name % "writing" + ".tsv", encoding="utf-8", errors="replace") as f:
            if not f.readline().startswith("from\tto\tleft"):
                sys.exit("%s.tsv is in the way, and it was not made here. Choose another folder." % (name % "writing"))
        os.remove(name % "writing" + ".tsv")
    if writing and not trouble:
        with open(name % "writing" + ".tsv", "w", encoding="utf-8") as f:
            f.write("\n".join(["from\tto\tleft\ttop\twidth\theight\ttext"] + spans(writing, wide, high, end)) + "\n")
        print("the writing on screen, with its times and places: %s" % (name % "writing" + ".tsv"))
    else:
        print("NOT READ: the writing on screen%s. %s Or look for it in the pictures." % (trouble, OUTSIDE))


def spans(writing, wide, high, end):
    """One row for each piece of writing: from when to when it is in the same place, in pixels of the recording."""
    shots = [(t, [r[1:] for r in rows if int(r[0]) == i]) for new, rows in writing for i, (t, _) in enumerate(new)]
    rows, there = [], []
    for time, found in shots + [(end, [])]:
        now = []
        for x, y, w, h, text in found:
            place = float(x) * wide, float(y) * high, float(w) * wide, float(h) * high
            before = next((t for t in there if t[2] == text and abs(t[1][0] - place[0]) < 8 and abs(t[1][1] - place[1]) < 8), None)
            if before:
                there.remove(before)
            now.append(before or (time, place, text))
        for begun, (x, y, w, h), text in there:   # gone, or somewhere else
            rows.append((begun, "%s\t%s\t%d\t%d\t%d\t%d\t%s" % (clock(begun, 2), clock(time, 2), x, y, math.ceil(w), math.ceil(h), text)))
        there = now
    return [row for _, row in sorted(rows, key=lambda r: r[0])]


# ---------- words
def audible(path):
    """Whether a file has sound in it. One that has none is removed, so that it is not used the next time."""
    loudest = re.search(r"max_volume: (-?[\d.]+)", said_by_ffmpeg("-i", path, "-af", "volumedetect")) if os.path.exists(path) else None
    if loudest and float(loudest[1]) > -50:
        return True
    if os.path.exists(path):
        os.remove(path)
    return False


def mac_voice(name):
    """The full name of a voice of the Mac, "Mónica (Spanish (Spain))" for "monica". For a wrong name the Mac would take an English voice and not tell."""
    plain = lambda text: "".join(ch for ch in unicodedata.normalize("NFKD", text) if not unicodedata.combining(ch)).lower()
    try:
        known = subprocess.run(["say", "-v", "?"], capture_output=True, text=True).stdout.splitlines()
    except FileNotFoundError:
        sys.exit("Only a Mac has the voices of `say`.")
    known = sorted({m[1] for m in (re.match(r"(.+?)\s+[a-z]{2,3}[_-]\w+\s+#", line) for line in known) if m})
    fit = [k for k in known if plain(k) == plain(name)] or [k for k in known if plain(k).split(" (")[0] == plain(name)]
    if len(fit) != 1:
        sys.exit("The Mac has %s voice \"%s\". Name one of: %s." % ("more than one" if fit else "no", name, ", ".join(fit or known)))
    return fit[0]


def write(path, text):
    """Writes a file. One that is there and says something else, perhaps corrected by hand, is kept beside it."""
    if os.path.exists(path):
        with open(path, encoding="utf-8", errors="replace") as f:
            if f.read() == text:
                return
        k = next(k for k in range(1, 1000) if not os.path.exists("%s-before-%d%s" % (os.path.splitext(path)[0], k, os.path.splitext(path)[1])))
        os.rename(path, "%s-before-%d%s" % (os.path.splitext(path)[0], k, os.path.splitext(path)[1]))
        print("%s was there already and differs: kept as …-before-%d" % (path, k))
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def listen(path, folder, language, names, track, start, end, whisper, fetch, longest, pause):
    """Writes every word with its time, and the quiet places, which come from the sound itself: a cut belongs there."""
    if not facts(path)["sound"]:
        sys.exit("This recording has no sound.")
    os.makedirs(folder, exist_ok=True)
    end = min(end or facts(path)["length"], facts(path)["length"])
    name = os.path.join(folder, "words" + ("-from-%g" % start if start else ""))
    with tempfile.TemporaryDirectory(dir=folder) as made:
        sound = made + "/sound.wav"
        ffmpeg("-ss", start, "-t", end - start, "-i", path, "-map", "0:a:%d" % track, "-af", "aresample=async=1:first_pts=0", "-ac", 1, "-ar", 16000, sound)
        heard = None if whisper else mac("words", sound, language, *[n.strip() for n in names.split(",") if n.strip()])
        if heard is not None and not heard.returncode:
            words = [(float(a), float(b), w) for a, b, w in (line.split("\t", 2) for line in heard.stdout.splitlines())]
            print("heard by macOS")
        else:
            if not whisper:
                print("macOS did not hear it%s. %s Trying Whisper." % (": " + heard.stderr.strip()[-300:] if heard else "", OUTSIDE))
            program = shutil.which("mlx_whisper") or shutil.which("whisper") or sys.exit("Whisper is not installed. Another program can give the words with their times.")
            quick = program.endswith("mlx_whisper")
            if not fetch and not quick and not os.path.exists(os.path.expanduser("~/.cache/whisper/large-v3-turbo.pt")):
                sys.exit("Whisper's model of 1.6 GB is not on this computer. With --fetch it is downloaded.")
            done = subprocess.run([program, sound, "--model", "mlx-community/whisper-large-v3-turbo" if quick else "turbo", "--language", language[:2], "--initial-prompt" if quick else "--initial_prompt", names,
                                   "--word-timestamps" if quick else "--word_timestamps", "True", "--condition-on-previous-text" if quick else "--condition_on_previous_text", "False",
                                   "--output-format" if quick else "--output_format", "json", "--output-dir" if quick else "--output_dir", made], capture_output=True, text=True, env=dict(os.environ, **({} if fetch else {"HF_HUB_OFFLINE": "1"})))
            if done.returncode or not os.path.exists(made + "/sound.json"):
                sys.exit("Whisper could not do it. If its model of 1.6 GB is not on this computer yet, --fetch downloads it. %s" % done.stderr[-600:])
            with open(made + "/sound.json", encoding="utf-8") as f:
                words = [(w["start"], w["end"], w["word"].strip()) for part in json.load(f)["segments"] for w in part.get("words", []) if w["start"] < end - start]
            print("heard by Whisper")
        limit = max(-60, min(-30, loudness(sound) - 20))
        told = said_by_ffmpeg("-i", sound, "-af", "silencedetect=n=%.0fdB:d=%s" % (limit, pause))
    quiet = list(zip([max(0, float(t)) for t in re.findall(r"silence_start: (-?[\d.]+)", told)], [float(t) for t in re.findall(r"silence_end: ([\d.]+)", told)] + [end - start]))
    for c, d in quiet:   # beside a quiet place the sound knows better where a word ends or begins
        k = sum(a + b < c + d for a, b, _ in words)
        if k and words[k - 1][0] < c < words[k - 1][1] + .6:
            words[k - 1] = words[k - 1][0], c, words[k - 1][2]
        if k < len(words) and words[k][0] - .6 < d < words[k][1]:
            words[k] = d, words[k][1], words[k][2]
    rows = sorted([(a, b, w) for a, b, w in words] + [(a, b, "") for a, b in quiet], key=lambda r: (r[0] + r[1]) / 2)
    write(name + ".tsv", "from\tto\tword\n" + "".join("%.2f\t%.2f\t%s\n" % (start + a, start + b, w or "(quiet)") for a, b, w in rows))
    captions, line = [], []
    for k, (a, b, w) in enumerate(words):
        line.append((a, b, w))
        after = words[k + 1][0] - b if k + 1 < len(words) else 9
        if after > .6 or len(" ".join([q[2] for q in line] + [w[2] for w in words[k + 1:k + 2]])) > longest or w[-1:] in ".?!" and len(line) > 3:
            captions.append((line[0][0], b, " ".join(q[2] for q in line)))
            line = []
    for k in range(len(captions) - 1):   # no flicker between two of them
        if captions[k + 1][0] - captions[k][1] < .6:
            captions[k] = captions[k][0], captions[k + 1][0], captions[k][2]
    stamp = lambda t: "%02d:%02d:%06.3f" % (t // 3600, t // 60 % 60, t % 60)
    write(name + ".srt", "".join("%d\n%s --> %s\n%s\n\n" % (k, stamp(start + a).replace(".", ","), stamp(start + b).replace(".", ","), w) for k, (a, b, w) in enumerate(captions, 1)))
    print("\n".join("%s  %s" % (clock(start + a), w) for a, b, w in captions))
    print("\nwords and quiet places: %s.tsv, as captions: %s.srt" % (name, name))


# ---------- the plan
class Plan:
    def __init__(self, path):
        self.folder = os.path.dirname(os.path.abspath(path))
        self.parts = os.path.join(self.folder, "parts")
        os.makedirs(self.parts, exist_ok=True)
        with open(path, encoding="utf-8") as f:
            try:
                self.top = json.load(f)
            except ValueError as e:
                sys.exit("%s is not valid JSON: %s" % (path, e))
        self.known(self.top, "the plan")
        self.clips = self.top.get("clips") or sys.exit("The plan has no clips.")
        for i, c in enumerate(self.clips):
            self.prepare(c, "Clip %d" % i)
        for s in self.top.get("sounds", []):
            self.known(s, "an item of sounds")
            s["file"] = self.file(s["file"])
        self.out = os.path.normpath(os.path.join(self.folder, self.top.get("out", "video.mp4")))
        first = next((c for c in self.clips if c["kind"] == "video"), None)
        w, h = self.top.get("size") or (size_of(first["from"], first.get("vf", "")) if first else (1920, 1080))
        self.w, self.h = int(w) // 2 * 2, int(h) // 2 * 2   # the usual video format needs even numbers
        rate = Fraction(facts(first["from"])["video"]["avg_frame_rate"].replace("0/0", "0")) if first else 0
        usual = next((r for r in (24, 25, 30, 50, 60) if rate <= r + .5), 60) if rate > 23.5 else 30   # a screen recording may have few pictures of its own
        self.fps = Fraction(str(self.top.get("fps", usual)))
        self.back = self.top.get("background", "#000000")
        self.captions = self.read_captions()
        for c in self.clips:
            c.get("view") and views(self, c, *((self.w, self.h) if c["kind"] == "colour" else size_of(c["from"], c.get("vf", ""))))   # wrong ones are refused at once
        self.free(self.out)
        self.voices()
        self.time()

    def known(self, given, what):
        wrong = set(given) - KEYS[what]
        if wrong:
            sys.exit("Unknown in %s: %s. Known: %s." % (what, ", ".join(sorted(wrong)), ", ".join(sorted(KEYS[what]))))

    def file(self, name):
        path = os.path.join(self.folder, os.path.expanduser(name))
        if not os.path.exists(path):
            sys.exit("There is no file %s" % path)
        return path

    def free(self, path):
        """Refuses a place for a new file where something is that was not made here, or that the plan uses."""
        used = [f for c in self.clips for f in self.files(c)] + [s["file"] for s in self.top.get("sounds", [])] + [c["speech"] for c in self.clips if c.get("speech")]
        used += [self.file(self.look["file"])] if self.look.get("file") else []
        if os.path.exists(path) and (any(os.path.samefile(path, u) for u in used) or not mine(path)):
            sys.exit("%s would be replaced, and it was not made here or is used in the plan. Choose another name or another folder for the plan." % path)

    def prepare(self, c, name):
        self.known(c, "a clip")
        if "from" not in c:
            sys.exit(name + " has no \"from\": a recording, a picture or a colour like #ffffff.")
        c["kind"] = "colour" if colour(c["from"]) else "video"
        if c["kind"] == "video":
            c["from"] = self.file(c["from"])
            known = facts(c["from"])
            if known["still"]:
                c["kind"] = "picture"
            elif not known["video"]:
                sys.exit("%s: %s has no picture. A file with sound only belongs in \"sounds\"." % (name, c["from"]))
        c["speed"] = float(c.get("speed", 1))
        if c["kind"] == "video":
            c["in"], c["out"] = seconds(c.get("in", 0)), seconds(c.get("out", known["length"]))
            if not 0 <= c["in"] < c["out"] <= known["length"] + .05 or c["speed"] <= 0:
                sys.exit("%s: from %s to %s does not fit into a recording of %.2f s." % (name, c["in"], c["out"], known["length"]))
            c["length"] = (c["out"] - c["in"]) / c["speed"]
        else:
            c["length"] = seconds(c.get("seconds", 0))
            if not c["length"] and not c.get("say") and not c.get("speech"):
                sys.exit(name + " needs \"seconds\", or words to say.")
        # A new voice replaces the old sound unless the plan says how loud the old one stays under it.
        c.setdefault("sound", "mute" if c.get("say") or c.get("speech") else "keep")
        if c["sound"] not in ("keep", "mute") and not isinstance(c["sound"], (int, float)):
            sys.exit(name + ": \"sound\" is \"keep\", \"mute\" or a number of decibels, like -18.")
        if c["kind"] == "video" and c["sound"] != "mute" and known["sound"] and c.get("track", 0) >= len(known["sound"]):
            sys.exit("%s: there is no sound track %s." % (name, c["track"]))
        risky = re.search(r"\b(ladspa|lv2|frei0r|a?metadata|a?sendcmd|a?zmq|vidstabdetect)\b|stats_file|log_path", "%s %s" % (c.get("vf", ""), c.get("af", "")))
        if risky:
            sys.exit("%s: the filter %s can start programs or write files, so it is not used here." % (name, risky[0]))
        for o in c.get("over", []):
            self.known(o, "an item of over")
            if len({"text", "image", "box", "cover"} & set(o)) != 1:
                sys.exit(name + ": each item of \"over\" is one text, image, box or cover.")
            if "image" in o:
                o["image"] = self.file(o["image"])
            self.place(o, name)

    def files(self, c):
        """Everything a clip is made from: when one of them changes, the clip is made again."""
        fonts = [i["font"] for i in [self.top, self.look, *c.get("over", [])] if i.get("font")]
        return [c["from"]] * (c["kind"] != "colour") + [o["image"] for o in c.get("over", []) if "image" in o] + [self.file(f) for f in fonts]

    def place(self, item, name):
        at = item.get("at", "bottom")
        if at not in ("top", "middle", "bottom") and not (isinstance(at, list) and len(at) == 2 and all(isinstance(n, (int, float)) for n in at[1:]) and (at[0] == "center" or isinstance(at[0], (int, float)))):
            sys.exit(name + ": \"at\" is \"top\", \"middle\", \"bottom\", [left, top] or [\"center\", top].")

    def read_captions(self):
        """The captions of an .srt or .vtt file, in the time of the new video; alone or with how they look."""
        given = self.top.get("captions")
        self.look = given if isinstance(given, dict) else {"file": given}
        self.known(self.look, "captions")
        self.place(self.look, "captions")
        if not self.look.get("file"):
            return []
        with open(self.file(self.look["file"]), encoding="utf-8-sig") as f:
            blocks = re.split(r"\n\s*\n", f.read().replace("\r", ""))
        found = []
        for b in blocks:
            m = re.search(r"([\d:]+[.,]\d+)\s*-->\s*([\d:]+[.,]\d+)[^\n]*\n(.+)", b, re.S)
            if m:
                found.append((seconds(m[1].replace(",", ".")), seconds(m[2].replace(",", ".")), re.sub(r"<[^>]+>", "", m[3]).strip()))
        return found

    def voices(self):
        """Has every text spoken that has no sound yet: by a voice of the Mac, "say Monica 160", or by kokoro.py, "kokoro af_heart".
        Another program is never started from here, because whoever allows this program to run has not allowed that one."""
        todo = {}
        for i, c in enumerate(self.clips):
            if c.get("say"):
                voice = c.get("voice") or self.top.get("voice") or sys.exit("Clip %d has words to say, but the plan has no \"voice\"." % i)
                name = "parts/voice-" + digest(voice, c["say"])
                c["speech"] = os.path.join(self.folder, name + ".wav")
                if not os.path.exists(c["speech"]) or not audible(c["speech"]):
                    with open(os.path.join(self.folder, name + ".txt"), "w", encoding="utf-8") as f:
                        f.write(c["say"])
                    todo.setdefault(voice, set()).add(name)
            elif c.get("speech"):
                c["speech"] = self.file(c["speech"])
        own = []
        for voice, names in todo.items():
            program, *options = shlex.split(voice)
            lines = "".join("%s.txt %s.wav\n" % (n, n) for n in sorted(names))
            if program == "say" and options:
                done = [subprocess.run(["say", "-v", mac_voice(options[0]), *(["-r", options[1]] if options[1:] else []), "-f", n + ".txt", "-o", n + ".wav", "--data-format=LEI16@24000"], cwd=self.folder).returncode for n in sorted(names)]
            elif program == "kokoro":
                done = [subprocess.run(["uv", "run", os.path.join(os.path.dirname(os.path.abspath(__file__)), "kokoro.py"), *options], cwd=self.folder, text=True, input=lines).returncode]
            else:
                own.append(lines)
                continue
            silent = [n for n in names if not audible(os.path.join(self.folder, n + ".wav"))]
            if any(done) or silent:
                sys.exit("The voice \"%s\" made no sound for %d of %d texts. In a sandbox the voices of the Mac are silent: run this outside of it." % (voice, len(silent), len(names)))
        if own:
            with open(os.path.join(self.parts, "to-say.txt"), "w", encoding="utf-8") as f:
                f.write("".join(own))
            sys.exit("%d texts have no sound yet. Each line of %s names a text file and the wav file to make from it, both counted from %s. Make them with your own voice program, then run this again."
                     % (sum(map(len, todo.values())), os.path.join(self.parts, "to-say.txt"), self.folder))

    def time(self):
        """Where each clip begins and ends, counted in pictures. A clip lasts at least as long as its words; its last picture stays until then."""
        at = 0.0
        for c in self.clips:
            words = float(c.get("say_at", .3)) + facts(c["speech"])["length"] + .5 if c.get("speech") else 0
            c["first"] = round(at * self.fps)
            at = max(at + max(c["length"], words), float((c["first"] + 1) / self.fps))   # at least one picture
            c["end"] = round(at * self.fps)
            c["at"], c["lasts"] = float(c["first"] / self.fps), float((c["end"] - c["first"]) / self.fps)
            c["held"] = max(0, c["lasts"] - c["length"]) if c["kind"] == "video" else 0

    def text(self):
        """The new timeline and what is left out, as a table."""
        rows = ["| Clip | New time | From | What |", "|---|---|---|---|"]
        for i, c in enumerate(self.clips):
            where = c["from"] if c["kind"] == "colour" else os.path.basename(c["from"])
            if c["kind"] == "video":
                where += " %s to %s" % (clock(c["in"], 2), clock(c["out"], 2)) + (", %g times as fast" % c["speed"] if c["speed"] != 1 else "")
            what = [c.get("note", ""), "says: " + c["say"] if c.get("say") else "", "sound: %s" % (c["sound"] if facts(c["from"])["sound"] else "none") if c["kind"] == "video" else "",
                    "last picture held %.1f s" % c["held"] if c["held"] > .1 else ""]
            rows.append("| %d | %s to %s | %s | %s |" % (i, clock(c["at"], 2), clock(c["at"] + c["lasts"], 2), where, "; ".join(w for w in what if w).replace("|", "/")))
        rows.append("\nTotal %s" % clock(self.clips[-1]["at"] + self.clips[-1]["lasts"], 2))
        for path in sorted({c["from"] for c in self.clips if c["kind"] == "video"}):
            gone, at = [], 0
            for a, b in sorted((c["in"], c["out"]) for c in self.clips if c["from"] == path):
                gone += [(at, a)] if a - at > .05 else []
                at = max(at, b)
            gone += [(at, facts(path)["length"])] if facts(path)["length"] - at > .05 else []
            rows.append("Left out of %s: %s" % (os.path.basename(path), ", ".join("%s to %s" % (clock(a, 2), clock(b, 2)) for a, b in gone) or "nothing"))
        return "\n".join(rows)


# ---------- pictures laid over the video
def drawn(plan, item):
    """The picture of a text or a box, and where it goes. `at` is top, middle, bottom, or the place of its top left corner,
    whose first number can be "center"."""
    def font_of(text, size):
        plain = all(ord(ch) < 0x250 or 0x2000 <= ord(ch) < 0x2070 for ch in text)
        path = item.get("font") or plan.top.get("font")
        path = plan.file(path) if path else next((f for f in (BOLD if plain else ()) + FONTS if os.path.exists(f)), None)
        return ImageFont.truetype(path, size) if path else ImageFont.load_default(size)

    if "box" in item:   # in pixels of the recording; `scale` is how many of them make one of the new video
        x, y, w, h = item["box"]
        line, colour, label = max(2, round(item.get("line", 5) * item["scale"])), item.get("color", "#ff9600"), item.get("label", "")
        size = max(8, round(item.get("size", plan.h // 32) * item["scale"]))
        font = font_of(label, size)
        wide, high = (round(font.getlength(label)) + size, round(size * 1.5)) if label else (0, 0)
        above = high if y - 2 * line - high >= 0 else 0   # the label stands over the box, or under it where there is no room
        picture = Image.new("RGBA", (max(round(w + 4 * line), wide + line), round(h + 4 * line) + high), (0, 0, 0, 0))
        pen = ImageDraw.Draw(picture)
        pen.rounded_rectangle((line, above + line, w + 3 * line, above + h + 3 * line), 3 * line, outline=colour, width=line)
        if label:
            top = 0 if above else h + 4 * line
            pen.rounded_rectangle((line, top, line + wide, top + high), size // 4, fill=colour)
            pen.text((line + wide / 2, top + high / 2), label, font=font, fill="#ffffff", anchor="mm")
        place = round(x - 2 * line), round(y - 2 * line - above)
    else:
        size = item.get("size", plan.h // 22)
        font = font_of(item["text"], size)
        lines = []
        for given in item["text"].split("\n"):
            line = ""
            for word in given.split(" "):
                longer = (line + " " + word).strip()
                if line and font.getlength(longer) > item.get("width", plan.w * .84):
                    lines.append(line)
                    longer = word
                line = longer
            lines.append(line)
        at, edge = item.get("at", "bottom"), size // 2
        w, h = round(max(map(font.getlength, lines))) + 2 * edge, round(len(lines) * size * 1.3) + edge
        picture = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        pen = ImageDraw.Draw(picture)
        pen.rounded_rectangle((0, 0, w - 1, h - 1), edge // 2, fill=item.get("back", "#000000b0"))
        for i, line in enumerate(lines):
            x = edge if isinstance(at, list) and at[0] != "center" else (w - font.getlength(line)) / 2
            pen.text((x, edge // 2 + (i + .5) * size * 1.3), line, font=font, fill=item.get("color", "#ffffff"), anchor="lm")
        middle = (plan.w - w) // 2
        place = [middle if at[0] == "center" else at[0], at[1]] if isinstance(at, list) else [middle, {"top": plan.h // 16, "middle": (plan.h - h) // 2, "bottom": plan.h - h - plan.h // 16}[at]]
    path = os.path.join(plan.parts, "drawn-%s.png" % digest(item, plan.w, plan.h, plan.top.get("font")))
    picture.save(path)
    return path, place


def caption_track(plan, c, name):
    """The captions of one clip as a list of pictures and how long each is shown; None if it has none."""
    empty, shown, at = os.path.join(plan.parts, "drawn-empty-%dx%d.png" % (plan.w, plan.h)), [], 0
    for a, b, words in plan.captions:
        a, b = max(a - c["at"], at), min(b - c["at"], c["lasts"])
        if b - a > .02:
            path, place = drawn(plan, dict(plan.look, text=words))
            full = path[:-4] + "-full.png"   # all of one size, as ffmpeg wants them
            page = Image.new("RGBA", (plan.w, plan.h), (0, 0, 0, 0))
            page.paste(Image.open(path), place)
            page.save(full)
            shown += [(empty, a - at)] if a - at > .001 else []
            shown.append((full, b - a))
            at = b
    if not shown:
        return None
    Image.new("RGBA", (plan.w, plan.h), (0, 0, 0, 0)).save(empty)
    path = os.path.join(plan.parts, name + "-captions.txt")
    with open(path, "w", encoding="utf-8") as f:
        f.write("".join("file '%s'\noption framerate 1000\nduration %.4f\n" % (os.path.basename(p), d) for p, d in shown + [(empty, 1), (empty, 1)]))
    return path


# ---------- one clip
def views(plan, c, sw, sh):
    """What is shown of the picture, as [(time, left, top, right, bottom)]. Never more than was asked for, except where nothing is."""
    given, shape = c.get("view") or [0, 0, sw, sh], plan.w / plan.h
    moves, found = isinstance(given[0], list), []
    for t, (x, y, w, h) in given if moves else [[0, given]]:
        wide, high = min(w, h * shape), min(h, w / shape)
        if wide > .985 * w and high > .985 * h:   # as good as the shape of the new video: trimmed to it
            x, y, w, h = x + (w - wide) / 2, y + (h - high) / 2, wide, high
        elif moves:
            wide, high = max(w, h * shape), max(h, w / shape)
            if wide > w and (x > 0 or x + w < sw) or high > h and (y > 0 or y + h < sh):
                sys.exit("A moving view must have the shape of the new video, %d to %d: %s would show more than it says. Make it %d wide or %d high." % (plan.w, plan.h, [x, y, w, h], h * shape, w / shape))
            x, y, w, h = x - (wide - w) / 2, y - (high - h) / 2, wide, high
        found.append((float(t), x, y, x + w, y + h))
    return found


def around(plan, c, o, place):
    """The colour that is around a place of the recording when its cover begins: the most frequent one in a ring of 8 pixels."""
    x, y, w, h = place
    at = ["-ss", c["in"] + seconds(o.get("from", 0)) * c["speed"]] if c["kind"] == "video" else []
    shot = Image.open(io.BytesIO(ffmpeg(*at, "-i", c["from"], "-frames:v", 1, "-vf", colours(c["from"]) + (c.get("vf") or "null"), "-f", "image2pipe", "-c:v", "png", "-"))).convert("RGB")
    seen = {}
    for box in ((x - 8, y - 8, x + w + 8, y), (x - 8, y + h, x + w + 8, y + h + 8), (x - 8, y, x, y + h), (x + w, y, x + w + 8, y + h)):
        box = max(0, box[0]), max(0, box[1]), min(shot.width, box[2]), min(shot.height, box[3])
        if box[0] < box[2] and box[1] < box[3]:
            for count, rgb in shot.crop(box).getcolors(1 << 24):
                seen.setdefault(tuple(v >> 3 for v in rgb), []).append((count, rgb))
    if not seen:
        return "#202020"
    most = max(seen.values(), key=lambda q: sum(count for count, _ in q))
    return "#%02x%02x%02x" % max(most)[1]


def picture_of(plan, i, before):
    """Makes the picture of clip i, with exactly as many frames as the timeline gives it. `before` is the last picture of the clip before."""
    c, fps, tick, over = plan.clips[i], plan.fps, 1 / plan.fps, plan.clips[i].get("over", [])
    n = c["end"] - c["first"]
    captioned = [q for q in plan.captions if q[1] > c["at"] and q[0] < c["at"] + c["lasts"]]
    name = "clip-" + digest({k: v for k, v in c.items() if k not in ("at", "first", "end", "note", "say", "speech")}, n, plan.w, plan.h, str(fps), plan.back, plan.top.get("font"),
                            plan.top.get("quality"), captioned and [(plan.captions, plan.look, c["at"])],
                            [(os.stat(f).st_mtime_ns, os.stat(f).st_size) for f in plan.files(c)], before if c.get("dissolve") else "", MYSELF)
    made = os.path.join(plan.parts, name + ".mp4")
    if os.path.exists(made):
        return made
    inputs, graph = [], []

    def add(*args):
        inputs.extend(args)
        return sum(a == "-i" for a in inputs) - 1

    counted = "settb=%s,setpts=N" % tick
    still = "[%d:v]loop=" + str(n) + ":1," + counted

    def recording(path, start, end, speed):
        """The picture that is there at each moment from start to end. A screen recording may show one for seconds, so it is read from the key picture before."""
        return "[%d:v:0]%ssettb=1/720000,setpts=PTS-%.6f/TB,fps=%s:start_time=0:round=up,trim=end_frame=%d,%s,fps=%s" % (
            add("-noaccurate_seek", "-ss", start, "-i", path), colours(path), start + facts(path)["start"], fps / Fraction(speed).limit_denominator(1000), max(1, math.ceil((end - start) / speed * fps - 1e-4)), counted, fps)

    if c["kind"] == "colour":
        sw, sh = plan.w, plan.h
        start = "[%d:v]trim=end_frame=%d,%s" % (add("-f", "lavfi", "-i", "color=c=%s:s=%dx%d:r=%s,format=gbrp" % (c["from"], sw, sh, fps)), n, counted)
    else:
        sw, sh = size_of(c["from"], c.get("vf", ""))
        start = recording(c["from"], c["in"], c["out"], c["speed"]) if c["kind"] == "video" else still % add("-i", c["from"])
    # A filter may change times and rates, so they are counted anew after it. Things are put together in RGB, so that their colours stay exact.
    graph.append(start + (",%s,fps=%s,%s" % (c["vf"], fps, counted) if c.get("vf") else "") + (",format=gbrp" if over or captioned or c.get("dissolve") else "") + ",tpad=stop=-1:stop_mode=clone[v]")
    seen = views(plan, c, sw, sh)

    def when(o, whole=round, last=round):
        """From which frame to which an item is there."""
        a, b = whole(seconds(o.get("from", 0)) * fps), last(min(seconds(o.get("to", c["lasts"])), c["lasts"]) * fps)
        return a, min(max(b, a + 1), n)

    def enabled(a, b):
        return "" if a <= 0 and b >= n else ":enable='gte(t,%.6f)*lt(t,%.6f)'" % ((a - .5) / fps, (b - .5) / fps)

    def lay(chain, x, y, a, b, fade):
        """Lays the picture that `chain` gives over the video, from frame a up to frame b. At a cut nothing fades: there it is simply there."""
        comes = ",fade=in:st=%.3f:d=%.3f:alpha=1" % (a / fps, fade) if fade and a > 0 else ""
        goes = ",fade=out:st=%.3f:d=%.3f:alpha=1" % (b / fps - fade, fade) if fade and b < n else ""
        graph.append("%s,format=rgba%s%s[o]" % (chain, comes, goes))
        graph.append("[v][o]overlay=%s:%s:format=gbrp%s[v]" % (x, y, enabled(a, b)))

    # On the recording itself, so that they move with it: first what is covered, then the boxes.
    for o in (o for o in over if "cover" in o):
        x, y, w, h = o["cover"]   # rather a bit more than a bit less, in place and in time
        x, y, right, low = max(0, math.floor(x)), max(0, math.floor(y)), min(sw, math.ceil(x + w)), min(sh, math.ceil(y + h))
        w, h, there = right - x, low - y, enabled(*when(o, lambda f: math.floor(f + Fraction(1, 1000)), lambda f: math.ceil(f - Fraction(1, 1000))))
        if w <= 0 or h <= 0:
            continue
        if o.get("fill") == "blur":
            graph += ["[v]split[v][o]", "[o]crop=%d:%d:%d:%d:exact=1,gblur=sigma=%d:steps=3[o]" % (w, h, x, y, max(12, min(w, h) // 2)), "[v][o]overlay=%d:%d:format=gbrp%s[v]" % (x, y, there)]
        else:
            fill = o.get("fill") or ("#202020" if c["kind"] == "colour" else around(plan, c, o, (x, y, w, h)))
            graph.append("[v]drawbox=%d:%d:%d:%d:color=%s:t=fill%s[v]" % (x, y, w, h, fill, there))
    for o in (o for o in over if "box" in o):
        path, (x, y) = drawn(plan, dict(o, scale=min(v[3] - v[1] for v in seen) / plan.w))
        lay(still % add("-i", path), x, y, *when(o), o.get("fade", .3))
    # The part that is shown. What is not in the recording gets the background colour.
    left, top = (max(0, -min(v[k] for v in seen)) for k in (1, 2))
    right, low = max(0, max(v[3] for v in seen) - sw), max(0, max(v[4] for v in seen) - sh)
    left, top, right, low = (-(-int(m + .999) // 2) * 2 for m in (left, top, right, low))
    if left or top or right or low:
        graph.append("[v]pad=%d:%d:%d:%d:color=%s[v]" % (sw + left + right, sh + top + low, left, top, plan.back))
    if len(seen) > 1:   # the smooth picture of a moving view looks two pixels further than its edge
        seen = [(t, a + 2 * (a > 0), b + 2 * (b > 0), x - 2 * (x < sw), y - 2 * (y < sh)) for t, a, b, x, y in seen]
    corners = [(t, (a + left, b + top, x + left, y + top)) for t, a, b, x, y in seen]
    if len(corners) == 1:
        a, b, x, y = corners[0][1]
        whole = "scale=%d:%d:flags=lanczos" % (plan.w, plan.h)
        if abs((x - a) / (y - b) * plan.h / plan.w - 1) > .002:   # another shape
            whole += ":force_original_aspect_ratio=decrease:force_divisible_by=2,pad=%d:%d:-1:-1:color=%s" % (plan.w, plan.h, plan.back)
        graph.append("[v]crop=%.0f:%.0f:%.0f:%.0f:exact=1,%s[v]" % (x - a, y - b, a, b, whole))
    else:
        def moving(k):
            text = "%.3f" % corners[0][1][k]
            for (t, p), (u, q) in zip(corners, corners[1:]):
                part = "clip((on/(%s)-%.4f)/%.4f,0,1)" % (fps, t, max(u - t, .001))
                text += "+(%.3f)*%s*%s*(3-2*%s)" % (q[k] - p[k], part, part, part)   # starts and ends softly
            return text
        x0, y0, x1, y1 = map(moving, range(4))
        graph.append("[v]perspective='%s':'%s':'%s':'%s':'%s':'%s':'%s':'%s':cubic:source:frame,scale=%d:%d:flags=lanczos[v]" % (x0, y0, x1, y0, x0, y1, x1, y1, plan.w, plan.h))
    # On the finished picture: pictures or videos, texts, captions, and the last picture of the clip before while it fades away.
    for o in (o for o in over if "text" in o or "image" in o):
        a, b = when(o)
        if "text" in o:
            path, (x, y) = drawn(plan, o)
            chain = still % add("-i", path)
        else:
            path, at = o["image"], o.get("at", [0, 0])
            x, y = at if isinstance(at, list) else ("center", {"top": "H/16", "middle": "(H-h)/2", "bottom": "H-h-H/16"}[at])
            x = "(W-w)/2" if x == "center" else x
            first = seconds(o.get("in", 0))
            chain = still % add("-i", path) if facts(path)["still"] else recording(path, first, first + float((b - a) / fps), 1) + ",setpts=PTS+%d,tpad=stop=-1:stop_mode=clone" % a
            chain += ",scale=%d:-2" % o["width"] if "width" in o else ""
        lay(chain, x, y, a, b, o.get("fade", .3))
    captions = caption_track(plan, c, name)
    if captions:
        k = add("-f", "concat", "-safe", 0, "-i", captions)
        graph += ["[%d:v]format=rgba,fps=%s,%s[o]" % (k, fps, counted), "[v][o]overlay=format=gbrp[v]"]
    with tempfile.TemporaryDirectory(dir=plan.parts) as made_in:
        if c.get("dissolve") and before:
            ffmpeg("-sseof", -1, "-i", before, "-update", 1, made_in + "/before.png")
            d = float(c["dissolve"])
            graph += [still % add("-i", made_in + "/before.png") + ",format=rgba,fade=out:st=0:d=%.3f:alpha=1[o]" % d, "[v][o]overlay=0:0:format=gbrp:enable='lt(t,%.4f)'[v]" % d]
        graph.append("[v]scale=out_color_matrix=bt709:out_range=tv,format=yuv420p,setsar=1[v]")
        ffmpeg("-copyts", *inputs, "-filter_complex", ";".join(graph), "-map", "[v]", "-frames:v", n, "-fps_mode", "passthrough", "-c:v", "libx264", "-preset", "fast", "-crf", plan.top.get("quality", 18),
               "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv", "-enc_time_base", tick, "-video_track_timescale", 90000, "-metadata", "comment=" + MADE, made_in + "/clip.mp4")
        os.replace(made_in + "/clip.mp4", made)
    return made


# ---------- the sound
def loudness(path):
    found = re.findall(r"I:\s+(-?[\d.]+) LUFS", said_by_ffmpeg("-i", path, "-af", "ebur128=framelog=quiet"))
    return float(found[-1]) if found else -70.0


def sound_of(plan, made_in):
    """All the sound of the new video in one file. What the plan keeps is not changed, except for 5 thousandths of a second at a cut, against clicks."""
    kept, spoken = [], []
    def goes_on(a, b):
        return a["kind"] == b["kind"] == "video" and a["held"] < 1 / plan.fps and abs(a["out"] - b["in"]) < .001 and all(a.get(k) == b.get(k) for k in ("from", "speed", "sound", "track", "af"))

    def exact(a, b):
        size = round(b["end"] / plan.fps * RATE) - round(a["first"] / plan.fps * RATE)
        return "aresample=%d,aformat=sample_fmts=flt:channel_layouts=stereo,apad=whole_len=%d,atrim=end_sample=%d" % (RATE, size, size)

    nothing = "-f", "lavfi", "-i", "anullsrc=r=%d:cl=stereo" % RATE
    for i, c in enumerate(plan.clips):
        if not i or not goes_on(plan.clips[i - 1], c):   # else it is in the piece before
            last = i
            while last + 1 < len(plan.clips) and goes_on(plan.clips[last], plan.clips[last + 1]):
                last += 1
            last = plan.clips[last]
            kept.append(os.path.join(made_in, "sound-%05d.wav" % i))
            if c["kind"] == "video" and c["sound"] != "mute" and facts(c["from"])["sound"]:
                speed, tempo, lasts = c["speed"], [], (last["out"] - c["in"]) / c["speed"]
                while speed < .5:   # the filter goes no lower in one step
                    tempo.append("atempo=0.5")
                    speed *= 2
                steps = ["aresample=async=1:first_pts=0", *tempo] + (["atempo=%g" % speed] if speed != 1 else []) + ([c["af"]] if c.get("af") else []) + (["volume=%gdB" % c["sound"]] if c["sound"] != "keep" else [])
                steps += ["afade=in:d=0.005", "afade=out:st=%.4f:d=0.005" % max(0, lasts - .005), exact(c, last)]
                ffmpeg("-ss", c["in"], "-t", last["out"] - c["in"], "-i", c["from"], "-map", "0:a:%d" % c.get("track", 0), "-af", ",".join(steps), "-c:a", "pcm_f32le", kept[-1])
            else:
                ffmpeg(*nothing, "-af", exact(c, last), "-c:a", "pcm_f32le", kept[-1])
        spoken.append(os.path.join(made_in, "words-%05d.wav" % i))
        if c.get("speech"):
            ffmpeg("-i", c["speech"], "-af", "adelay=%d:all=1,%s" % (float(c.get("say_at", .3)) * 1000, exact(c, c)), "-c:a", "pcm_f32le", spoken[-1])
        else:
            ffmpeg(*nothing, "-af", exact(c, c), "-c:a", "pcm_f32le", spoken[-1])

    def joined(paths, name):
        with open(os.path.join(made_in, name + ".txt"), "w", encoding="utf-8") as f:
            f.write("".join("file '%s'\n" % os.path.basename(p) for p in paths))
        ffmpeg("-f", "concat", "-safe", 0, "-i", os.path.join(made_in, name + ".txt"), "-c", "copy", "-rf64", "auto", os.path.join(made_in, name + ".wav"))
        return os.path.join(made_in, name + ".wav")

    original, voice = joined(kept, "original"), joined(spoken, "spoken")
    inputs, graph, names = ["-i", original, "-i", voice], ["[0:a]anull[a0]"], ["[a0]"]
    if any(c.get("speech") for c in plan.clips):   # as loud as the sound that stays
        beside = loudness(original)
        graph.append("[1:a]volume=%.2fdB,alimiter=limit=0.8:level=disabled:latency=1[a1]" % ((beside if beside > -45 else -16) - loudness(voice)))
        names.append("[a1]")
    total = plan.clips[-1]["end"] / plan.fps
    for k, s in enumerate(plan.top.get("sounds", []), 2):
        at, start = seconds(s.get("at", 0)), seconds(s.get("in", 0))
        piece = seconds(s.get("out", facts(s["file"])["length"])) - start
        lasts = float(total) - at if s.get("loop") else min(piece, float(total) - at)
        if piece <= 0 or lasts <= 0:
            sys.exit("The sound %s would not be heard: look at its \"in\", \"out\" and \"at\"." % s["file"])
        inputs += ["-ss", start, "-t", piece, "-i", s["file"]]
        steps = ["aresample=%d,aformat=sample_fmts=flt:channel_layouts=stereo,volume=%gdB" % (RATE, s.get("gain", 0))]
        steps += ["aloop=loop=-1:size=%d,asetpts=N/SR/TB" % (piece * RATE)] if s.get("loop") else []
        steps += ["atrim=end=%.4f" % lasts]
        steps += ["afade=in:d=%s" % s["fade_in"]] if s.get("fade_in") else []
        steps += ["afade=out:st=%.3f:d=%s" % (lasts - s["fade_out"], s["fade_out"])] if s.get("fade_out") else []
        graph.append("[%d:a]%s,adelay=%d:all=1[a%d]" % (k, ",".join(steps), at * 1000, k))
        names.append("[a%d]" % k)
    graph.append("%samix=inputs=%d:normalize=0:duration=first[a]" % ("".join(names), len(names)))
    mixed = os.path.join(made_in, "mixed.wav")
    ffmpeg(*inputs, "-filter_complex", ";".join(graph), "-map", "[a]", "-c:a", "pcm_f32le", "-rf64", "auto", mixed)
    if "loudness" in plan.top:   # one change for the whole video, so that quiet and loud keep their distance
        return mixed, "volume=%.2fdB,alimiter=limit=0.89:level=disabled:latency=1" % (plan.top["loudness"] - loudness(mixed))
    return mixed, "anull"


def build(plan, only=None):
    """The whole video, or as preview.mp4 only the clips from only[0] to only[1]."""
    first, last = only or (0, len(plan.clips) - 1)
    if not 0 <= first <= last < len(plan.clips):
        sys.exit("The clips are counted from 0 to %d." % (len(plan.clips) - 1))
    begin = first
    while begin and plan.clips[begin].get("dissolve"):   # it needs the last picture of the one before
        begin -= 1
    out = os.path.join(plan.folder, "preview.mp4") if only else plan.out
    plan.free(out)
    made = []
    for i in range(begin, last + 1):
        made.append(picture_of(plan, i, made[-1] if made else ""))
        print("clip %d of %d" % (i, len(plan.clips) - 1), flush=True)
    part = ["-ss", plan.clips[first]["at"], "-t", plan.clips[last]["at"] + plan.clips[last]["lasts"] - plan.clips[first]["at"]] if only else []
    with tempfile.TemporaryDirectory(dir=os.path.dirname(out)) as made_in:
        with open(made_in + "/clips.txt", "w", encoding="utf-8") as f:   # with the length of each, or hundreds of them drift apart from the sound
            f.write("".join("file '%s'\nduration %.6f\n" % (os.path.relpath(p, made_in), c["lasts"]) for p, c in zip(made[first - begin:], plan.clips[first:])))
        mixed, change = sound_of(plan, made_in)
        ffmpeg("-f", "concat", "-safe", 0, "-i", made_in + "/clips.txt", *part, "-i", mixed, "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-af", change, "-c:a", "aac", "-b:a", "192k", "-ar", RATE,
               "-metadata", "comment=" + MADE, "-movflags", "+faststart", made_in + "/new.mp4")
        os.replace(made_in + "/new.mp4", out)
    if not only:
        for old in os.listdir(plan.parts):   # of earlier plans
            old = os.path.join(plan.parts, old)
            if re.fullmatch(r"clip-[0-9a-f]{12}\.mp4", os.path.basename(old)) and old not in made and mine(old) and not any(os.path.samefile(old, f) for c in plan.clips for f in plan.files(c)):
                os.remove(old)
    print(out)


# ---------- the finished video
def check(plan):
    known, wanted = facts(plan.out), plan.clips[-1]["end"]
    listed = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts_time", "-of", "csv=p=0", plan.out], capture_output=True, text=True).stdout
    times = sorted(float(t.strip(",")) for t in listed.split())
    has, late = len(times), max((abs(t - k / plan.fps) for k, t in enumerate(times)), default=0)
    shown = float(known["video"].get("duration", has / plan.fps))
    sound = float(known["sound"][0].get("duration", 0))
    print("pictures: %d, planned %d%s" % (has, wanted, "" if has == wanted and late < .4 / plan.fps else "  <-- WRONG, build it again"))
    print("length: picture %.2f s, sound %.2f s%s; loudness %.1f LUFS" % (shown, sound, "" if abs(shown - sound) < .1 and abs(shown - wanted / plan.fps) < .1 else "  <-- WRONG", loudness(plan.out)))

    def at(time):
        i = next((i for i, c in enumerate(plan.clips) if time < c["at"] + c["lasts"]), len(plan.clips) - 1)
        c = plan.clips[i]
        return "clip %d%s" % (i, "" if c["kind"] == "video" else ", a " + c["kind"]) + (", its last picture is held" if c["held"] > .1 else "")

    told = said_by_ffmpeg("-i", plan.out, "-vf", "blackdetect=d=0.4:pix_th=0.06,freezedetect=n=0.0005:d=8", "-af", "silencedetect=n=-50dB:d=2")
    for what, start, end in (("black", r"black_start:([\d.]+)", r"black_end:([\d.]+)"), ("nothing moves", r"freeze_start: ([\d.]+)", r"freeze_end: ([\d.]+)"), ("silent", r"silence_start: (-?[\d.]+)", r"silence_end: ([\d.]+)")):
        ends = re.findall(end, told)
        for k, a in enumerate(re.findall(start, told)):
            print("%s: %s to %s (%s)" % (what, clock(max(0, float(a))), clock(float(ends[k])) if k < len(ends) else "the end", at(float(a) + .05)))
    if plan.top.get("private"):
        with contextlib.redirect_stdout(io.StringIO()):
            look(plan.out, os.path.join(plan.folder, "final"), .5, 0, None)
        plain = lambda text: re.sub(r"\W", "", text).lower()
        try:
            with open(os.path.join(plan.folder, "final", "writing.tsv"), encoding="utf-8") as f:
                seen = [line.rstrip("\n").split("\t") for line in f][1:]
            found = [r for r in seen if any(plain(p) in plain(r[6]) for p in plan.top["private"])]
            print("\n".join("PRIVATE and still to be read: %s, %s to %s (%s)" % (r[6], r[0], r[1], at(seconds(r[0]) + .05)) for r in found) or "private: none of it can be read in a picture every half second")
        except FileNotFoundError:
            print("private: NOT CHECKED, the writing cannot be read by itself here. " + OUTSIDE)
    clear(os.path.join(plan.folder, "cuts-%s.jpg"))
    pictures, count = [], 0
    for i, c in enumerate(plan.clips):
        times = {.02, min(.5, c["lasts"] / 3), c["lasts"] / 2, c["lasts"] - 1.5 / float(plan.fps)}
        times |= {(seconds(o.get("from", 0)) + min(seconds(o.get("to", c["lasts"])), c["lasts"])) / 2 for o in c.get("over", [])}   # everything that lies over it is seen once
        for t in sorted({int(max(0, min(t, c["lasts"] - 1.5 / float(plan.fps))) * 10): t for t in times}.values()):   # not two of nearly the same moment
            t = c["at"] + max(0, min(t, c["lasts"] - 1.5 / float(plan.fps)))
            shot = ffmpeg("-ss", "%.3f" % t, "-i", plan.out, "-frames:v", 1, "-vf", "scale=480:480:force_original_aspect_ratio=decrease", "-f", "image2pipe", "-c:v", "png", "-")
            pictures.append(("%d   %s" % (i, clock(t)), Image.open(io.BytesIO(shot)).convert("RGB")))
        while len(pictures) >= 16 or pictures and i == len(plan.clips) - 1:
            count += 1
            sheet(pictures[:16], os.path.join(plan.folder, "cuts-%03d.jpg" % count))
            pictures = pictures[16:]
    print("%d sheet(s) with the beginning, middle and end of every clip: %s" % (count, os.path.join(plan.folder, "cuts-*.jpg")))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    looks = commands.add_parser("look")
    looks.add_argument("recording")
    looks.add_argument("folder")
    looks.add_argument("--every", type=float, default=1)
    looks.add_argument("--from", dest="start", type=seconds, default=0)
    looks.add_argument("--to", type=seconds)
    looks.add_argument("--size", type=int, default=480, help="the longer side of each picture on a sheet")
    looks.set_defaults(does=lambda g: look(g.recording, g.folder, g.every, g.start, g.to, g.size))
    listens = commands.add_parser("listen")
    listens.add_argument("recording")
    listens.add_argument("folder")
    listens.add_argument("--language", default="en-US")
    listens.add_argument("--names", default="", help="names and special words that will come up, with commas")
    listens.add_argument("--track", type=int, default=0)
    listens.add_argument("--from", dest="start", type=seconds, default=0)
    listens.add_argument("--to", type=seconds)
    listens.add_argument("--whisper", action="store_true", help="use Whisper also where macOS could do it")
    listens.add_argument("--fetch", action="store_true", help="let Whisper download its model of 1.6 GB")
    listens.add_argument("--line", type=int, default=42, help="the longest caption, in letters; about 24 for upright video")
    listens.add_argument("--pause", type=float, default=.2, help="the shortest quiet place, in seconds")
    listens.set_defaults(does=lambda g: listen(g.recording, g.folder, g.language, g.names, g.track, g.start, g.to, g.whisper, g.fetch, g.line, g.pause))
    for name in ("plan", "build", "check"):
        commands.add_parser(name).add_argument("plan")
    commands.choices["build"].add_argument("--clip", type=lambda t: tuple(int(n) for n in (t.split("-") * 2)[:2]), help="one clip or a few, like 3 or 3-5, counted from 0")
    given = parser.parse_args()
    if "does" in given:
        return given.does(given)
    plan = Plan(given.plan)
    if given.command == "plan":
        print(plan.text())
    elif given.command == "build":
        build(plan, given.clip)
    else:
        check(plan)


if __name__ == "__main__":
    main()
