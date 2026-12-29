# /// script
# requires-python = ">=3.9"
# dependencies = ["pillow"]
# ///
"""uv run test_edit.py: small made-up recordings in which every picture carries its own number."""
import array, contextlib, io, json, math, os, shutil, subprocess, sys, tempfile, unittest
from unittest import mock
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edit
from PIL import Image, ImageDraw

W, H, FPS = 320, 240, 30


def numbered(k, w=W, h=H, back=(40, 90, 160)):
    """A picture with its number written as ten black or white squares along the top."""
    p = Image.new("RGB", (w, h), back)
    for b in range(10):
        ImageDraw.Draw(p).rectangle((b * 32, 0, b * 32 + 31, 39), fill="white" if k >> b & 1 else "black")
    return p


def number(p):
    return sum((p.convert("L").getpixel((b * 32 + 16, 20)) > 128) << b for b in range(10))


def frames(path, vf="null"):
    w, h = edit.size_of.__wrapped__(path, vf)
    raw = edit.ffmpeg("-i", path, "-vf", vf, "-f", "rawvideo", "-pix_fmt", "rgb24", "-")
    return [Image.frombytes("RGB", (w, h), raw[i:i + w * h * 3]) for i in range(0, len(raw), w * h * 3)]


def samples(path, *more):
    a = array.array("f")
    a.frombytes(edit.ffmpeg("-i", path, *more, "-ac", 1, "-ar", 48000, "-f", "f32le", "-"))
    return a


def level(a):
    return math.sqrt(sum(x * x for x in a) / max(1, len(a)))


def near(a, b, by=14):
    return all(abs(x - y) <= by for x, y in zip(a, b))


class Edits(unittest.TestCase):
    maxDiff = 700

    @classmethod
    def setUpClass(cls):
        cls.top = tempfile.mkdtemp()
        cls.rec = os.path.join(cls.top, "a recording's name.mov")
        cls.record(cls.rec, [(numbered(k), 1) for k in range(300)])

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.top)

    @staticmethod
    def record(path, shown, sound="aevalsrc=0.3*sin(2*PI*t*(300+40*t)):s=48000:d=10", *more):
        """`shown` is a list of pictures and how many thirtieths of a second each stays."""
        folder = tempfile.mkdtemp(dir=os.path.dirname(path))
        with open(folder + "/list", "w") as f:
            for i, (p, n) in enumerate(shown):
                p.save("%s/%05d.png" % (folder, i))
                f.write("file '%05d.png'\noption framerate 30\nduration %.6f\n" % (i, n / FPS))
            f.write("file '%05d.png'\n" % i)
        edit.ffmpeg("-f", "concat", "-safe", 0, "-i", folder + "/list", "-f", "lavfi", "-i", sound, *more, "-fps_mode", "vfr", "-t", sum(n for _, n in shown) / FPS,
                    "-c:v", "libx264", "-crf", 12, "-pix_fmt", "yuv420p", "-g", 90, "-c:a", "pcm_s16le", path)
        shutil.rmtree(folder)

    def setUp(self):
        self.dir = tempfile.mkdtemp(dir=self.top)

    def plan(self, *clips, **top):
        path = os.path.join(self.dir, "plan.json")
        with open(path, "w") as f:
            json.dump(dict({"out": "new.mp4", "clips": [dict({"from": self.rec}, **c) for c in clips]}, **top), f)
        return path

    def make(self, *clips, **top):
        plan = self.plan(*clips, **top)
        try:
            self.quiet("build", plan)
        except SystemExit as e:
            if "to-say.txt" not in str(e) or not self.speaks:
                raise
            for line in self.read("parts/to-say.txt").splitlines():   # a voice program of one's own
                text, wav = line.split()
                with open(self.dir + "/spoken", "a") as f:
                    f.write(text + "\n")
                edit.ffmpeg("-f", "lavfi", "-i", self.speaks, "-ar", 24000, os.path.join(self.dir, wav))
            self.quiet("build", plan)
        return os.path.join(self.dir, "new.mp4")

    def mixed(self):
        """The sound just before it is packed into the video, which tests compare sample by sample."""
        return self.sound

    def quiet(self, *args):
        edit.facts.cache_clear()   # as if it were started anew
        out = io.StringIO()
        whole = edit.sound_of

        def kept(plan, made_in):
            path, change = whole(plan, made_in)
            self.sound = samples(path)
            return path, change
        with contextlib.redirect_stdout(out), mock.patch.object(sys, "argv", ["edit.py", *map(str, args)]), mock.patch.object(edit, "sound_of", kept):
            edit.main()
        return out.getvalue()

    def read(self, name):
        with open(os.path.join(self.dir, name)) as f:
            return f.read()

    def refused(self, *clips, **top):
        with self.assertRaises(SystemExit) as e:
            self.make(*clips, **top)
        return str(e.exception)

    speaks = None

    def voice(self, length):
        """A voice that says every text as a tone of this length."""
        self.speaks = "sine=900:d=%s" % length
        return "my own"

    # ---------- cutting
    def test_cuts_keep_exactly_the_pictures_and_the_sound_that_were_asked_for_in_the_new_order(self):
        new = self.make({"in": 5, "out": "0:06"}, {"in": 1, "out": 1.5})
        self.assertEqual([number(p) for p in frames(new)], [*range(150, 180), *range(30, 45)])
        mixed, old = self.mixed(), samples(self.rec)
        self.assertEqual(len(mixed), 72000)
        for new_at, old_at, n in ((0, 5, 1), (1, 1, .5)):
            a, b = mixed[int(new_at * 48000) + 300:int((new_at + n) * 48000) - 300], old[int(old_at * 48000) + 300:int((old_at + n) * 48000) - 300]
            self.assertLess(max(abs(x - y) for x, y in zip(a, b)), 2e-4)

    def test_a_cut_that_goes_on_where_it_stopped_leaves_no_gap_in_the_sound(self):
        self.make({"in": 1, "out": 1.35}, {"in": 1.35, "out": 1.7}, {"in": 1.7, "out": 3})
        mixed, old = self.mixed(), samples(self.rec)
        self.assertLess(max(abs(x - y) for x, y in zip(mixed[300:95700], old[48300:143700])), 2e-4)

    def test_a_screen_recording_that_holds_one_picture_for_seconds_is_cut_at_the_right_picture(self):
        rec = os.path.join(self.dir, "screen.mov")
        self.record(rec, [(numbered(1), 5), (numbered(2), 130), (numbered(3), 60), (numbered(4), 30)])
        new = self.make({"from": rec, "in": 3, "out": 5})   # at 30 a second, although it has only four pictures of its own
        self.assertEqual([number(p) for p in frames(new)], [2] * 45 + [3] * 15)
        with mock.patch.object(edit, "sheet") as made:
            self.quiet("look", rec, self.dir, "--from", 3)
        self.assertEqual([(label, number(p.resize((W, H)))) for label, p in made.call_args[0][0]], [("0:03.0", 2), ("0:05.0", 3), ("0:07.0", 4)])

    def test_faster_and_slower(self):
        new = self.make({"in": 2, "out": 4, "speed": 2}, {"in": 2, "out": 2.2, "speed": .25})
        seen = [number(p) for p in frames(new)]
        self.assertEqual(len(seen), 30 + 24)
        self.assertTrue(all(abs(n - (60 + 2 * i)) <= 1 for i, n in enumerate(seen[:30])), seen)
        self.assertTrue(all(abs(n - (60 + i / 4)) <= 1 for i, n in enumerate(seen[30:])), seen)
        self.assertGreater(level(samples(new)[60000:80000]), .1)

    def test_a_picture_that_comes_later_than_the_sound_stays_with_it(self):
        late = self.dir + "/late.mov"
        edit.ffmpeg("-itsoffset", .5, "-i", self.rec, "-i", self.rec, "-map", "0:v", "-map", "1:a", "-c", "copy", "-t", 5, late)
        self.assertEqual([number(p) for p in frames(self.make({"from": late, "in": 0, "out": 2}))], [0] * 15 + list(range(45)))

    def test_clips_shorter_than_a_picture_get_one_each(self):
        new = self.make(*[{"from": "#ffffff", "seconds": .01}] * 5, {"in": 1, "out": 1.05, "speed": 8}, {"in": 2, "out": 2.5}, size=[W, H], fps=30)
        self.assertEqual([number(p) for p in frames(new)][5:], [30, *range(60, 75)])
        self.assertAlmostEqual(len(self.mixed()) / 48000, 21 / 30, places=3)

    def test_filters_of_the_plan_cannot_change_how_long_a_clip_is_or_uncover_it(self):
        new = self.make({"in": 1, "out": 2, "vf": "fps=10", "over": [{"cover": [0, 40, 320, 200], "fill": "#ff00ff"}]}, {"in": 1, "out": 2, "vf": "setpts=PTS+3/TB,reverse"}, {"from": "#00ff00", "seconds": .5, "vf": "reverse"})
        seen = frames(new)
        self.assertEqual(len(seen), 75)
        self.assertTrue(all(near(p.getpixel((160, 200)), (255, 0, 255), 24) for p in seen[:30]))
        self.assertEqual([number(p) for p in seen[30:60]], list(range(59, 29, -1)))

    def test_many_small_cuts_do_not_drift(self):
        clips = [{"in": k / 14, "out": k / 14 + .1333} for k in range(120)]
        new = self.make(*clips)
        self.assertAlmostEqual(len(self.mixed()) / 48000, 16, places=1)
        self.assertEqual(len(frames(new)), 480)
        times = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries", "packet=pts_time", "-of", "csv=p=0", new], capture_output=True, text=True).stdout
        times = sorted(float(t.strip(",")) for t in times.split())
        self.assertLess(max(abs(t - k / 30) for k, t in enumerate(times)), .004)   # each picture at its moment, also after 120 cuts
        self.assertIn("planned 480\n", self.quiet("check", self.dir + "/plan.json"))

    # ---------- a new voice
    def test_new_words_replace_the_old_sound_and_the_last_picture_waits_for_them(self):
        new = self.make({"in": 1, "out": 2, "say": "It's \"new\"\nwords"}, {"in": 5, "out": 6}, voice=self.voice(2))
        seen = [number(p) for p in frames(new)]
        self.assertEqual(seen, [*range(30, 60), *[59] * 54, *range(150, 180)])   # .3 + 2 + .5 seconds
        mixed = self.mixed()
        self.assertLess(level(mixed[:14000]), .001)
        self.assertGreater(level(mixed[20000:100000]), .05)
        old = samples(self.rec)[241000:287000]
        self.assertLess(max(abs(a - b) for a, b in zip(mixed[int(2.8 * 48000) + 1000:], old)), 2e-4)   # the kept sound is untouched
        self.assertEqual(self.read(self.read("spoken").split("\n")[0]), "It's \"new\"\nwords")

    def test_the_old_sound_can_stay_quietly_under_the_new_words_and_only_changed_words_are_spoken_again(self):
        voice = self.voice(.5)
        self.make({"in": 1, "out": 4, "say": "one", "sound": -20}, {"in": 5, "out": 6, "say": "two"}, voice=voice)
        mixed, old = self.mixed(), samples(self.rec)
        self.assertAlmostEqual(level(mixed[96000:140000]) / level(old[144000:188000]), .1, places=2)
        self.make({"in": 1, "out": 4, "say": "one", "sound": -20}, {"in": 5, "out": 6, "say": "three"}, voice=voice)
        self.assertEqual(len(self.read("spoken").splitlines()), 3)

    def test_a_voice_that_makes_no_sound_is_reported(self):
        self.speaks = "anullsrc=r=24000:d=1"   # silent, as the Mac's voices are in a sandbox
        for _ in range(2):   # the silent file is not taken for a good one the next time
            self.assertIn("1 texts have no sound yet", self.refused({"in": 1, "out": 2, "say": "hello"}, voice="my own"))
        self.assertIn("no \"voice\"", self.refused({"in": 1, "out": 2, "say": "hello"}))

    @unittest.skipUnless(shutil.which("say"), "needs a Mac")
    def test_the_voices_of_the_mac(self):
        self.make({"in": 1, "out": 2, "say": "Hello there."}, voice="say Samantha 160")
        self.assertGreater(level(self.mixed()), .01)
        self.assertIn("has no voice \"Nobody\"", self.refused({"in": 1, "out": 2, "say": "Hello."}, voice="say Nobody"))
        listed = "Eddy (German (Germany)) de_DE    # Hallo!\nEddy (English (UK)) en_GB    # Hello!\nMónica (Spanish (Spain)) es_ES    # ¡Hola!\nAnna                de_DE    # Hallo!\n"
        with mock.patch.object(edit.subprocess, "run", return_value=mock.Mock(stdout=listed)):
            self.assertEqual([edit.mac_voice(n) for n in ("monica", "Eddy (German (Germany))", "Anna")], ["Mónica (Spanish (Spain))", "Eddy (German (Germany))", "Anna"])
            with self.assertRaisesRegex(SystemExit, "more than one voice"):
                edit.mac_voice("Eddy")

    def test_a_plan_cannot_start_programs_or_write_files(self):
        self.assertIn("no sound yet", self.refused({"in": 1, "out": 2, "say": "hello"}, voice="touch started; cat"))
        self.assertIn("can start programs or write files", self.refused({"in": 1, "out": 2, "vf": "metadata=print:file=written"}))
        self.assertFalse(os.path.exists(self.dir + "/started") or os.path.exists(self.dir + "/written"))

    def test_music_starts_where_it_should_and_ends_with_the_video(self):
        tone = self.dir + "/tone.wav"
        edit.ffmpeg("-f", "lavfi", "-i", "sine=500:d=1", tone)
        new = self.make({"in": 0, "out": 4, "sound": "mute"}, sounds=[{"file": "tone.wav", "at": 1, "loop": True, "gain": -6}])
        mixed = self.mixed()
        self.assertEqual(len(mixed), 4 * 48000)
        self.assertLess(level(mixed[:47000]), .001)
        self.assertAlmostEqual(level(mixed[60000:180000]) / level(samples(tone)), .5, places=2)
        self.assertEqual(len(frames(new)), 120)

    def test_a_loop_repeats_only_the_part_that_was_asked_for(self):
        edit.ffmpeg("-f", "lavfi", "-i", "aevalsrc='if(lt(t,1),0.2*sin(2*PI*500*t),0.8*sin(2*PI*2000*t))':d=2:s=48000", self.dir + "/two.wav")
        self.make({"in": 0, "out": 4, "sound": "mute"}, sounds=[{"file": "two.wav", "out": 1, "loop": True}])
        self.assertLess(max(map(abs, self.mixed())), .22)
        self.assertGreater(level(self.mixed()[150000:]), .1)

    def test_the_whole_video_is_brought_to_the_loudness_that_was_asked_for(self):
        new = self.make({"in": 0, "out": 5, "sound": -12}, loudness=-20)
        self.assertAlmostEqual(edit.loudness(new), -20, delta=.7)

    # ---------- what is shown
    def test_a_part_of_the_picture_fills_the_new_video_and_other_shapes_get_a_background(self):
        quarters = Image.new("RGB", (W, H), "#c02020")
        for box, fill in (((160, 0, 319, 119), "#20c020"), ((0, 120, 159, 239), "#2020c0"), ((160, 120, 319, 239), "#c0c020")):
            ImageDraw.Draw(quarters).rectangle(box, fill=fill)
        quarters.save(self.dir + "/q.png")
        new = self.make({"from": "q.png", "seconds": .2, "view": [160, 120, 160, 120]}, {"from": "q.png", "seconds": .2, "view": [0, 0, 120, 120]},
                        {"from": "q.png", "seconds": 2, "view": [[0, [0, 0, 160, 120]], [.5, [0, 0, 160, 120]], [1.5, [160, 120, 160, 120]]]}, size=[640, 480], background="#ffffff")
        seen = frames(new)
        self.assertEqual(seen[0].size, (640, 480))
        for x, y in ((5, 5), (634, 474)):
            self.assertTrue(near(seen[2].getpixel((x, y)), (0xc0, 0xc0, 0x20)), seen[2].getpixel((x, y)))
        self.assertTrue(near(seen[8].getpixel((20, 240)), (255, 255, 255)), seen[8].getpixel((20, 240)))
        self.assertTrue(near(seen[8].getpixel((320, 240)), (0xc0, 0x20, 0x20)))
        moving = seen[12:]
        self.assertTrue(near(moving[14].getpixel((600, 440)), (0xc0, 0x20, 0x20)))
        self.assertEqual([near(moving[30].getpixel(p), q, 20) for p, q in (((20, 20), (0xc0, 0x20, 0x20)), ((620, 460), (0xc0, 0xc0, 0x20)), ((620, 20), (0x20, 0xc0, 0x20)))], [True] * 3)
        self.assertTrue(near(moving[-1].getpixel((5, 5)), (0xc0, 0xc0, 0x20)))

    def test_a_covered_place_is_never_seen_also_when_the_view_moves(self):
        new = self.make({"in": 0, "out": 2, "over": [{"cover": [0, 0, 320, 40], "fill": "#ff00ff"}], "view": [[0, [0, 0, 320, 240]], [1, [0, 0, 160, 120]]]},
                        {"in": 2, "out": 4, "over": [{"cover": [0, 0, 64, 40], "from": .5, "to": 1, "fill": "#ff00ff"}, {"cover": [0, 100, 320, 60], "fill": "blur"}]})
        seen = frames(new)
        self.assertTrue(all(near(p.getpixel((q, 8)), (255, 0, 255), 24) for p in seen[:60] for q in (4, 150, 310)))
        covered = [i for i, p in enumerate(seen[60:]) if near(p.getpixel((30, 20)), (255, 0, 255), 24)]
        self.assertEqual(covered, list(range(15, 30)))

    def test_a_cover_never_comes_too_late_or_ends_too_early(self):
        for speed in (1, 8):
            new = self.make({"in": 0, "out": 8, "speed": speed, "over": [{"cover": [0.4, 40.6, 319.2, 199], "from": 2.0001 / speed, "to": 4.0001 / speed, "fill": "#ff00ff"}]})
            for p in frames(new):
                k = number(p)
                self.assertEqual(near(p.getpixel((160, 200)), (255, 0, 255), 24), 60 <= k <= 120 if speed == 1 else k >= 53 and k <= 127 and near(p.getpixel((160, 200)), (255, 0, 255), 24), k)
                self.assertTrue(near(p.getpixel((160, 200)), (255, 0, 255), 24) or not 60 < k < 120, k)

    def test_a_cut_between_two_pictures_shows_the_earlier_one_also_where_time_is_counted_coarsely(self):
        coarse = self.dir + "/coarse.mov"
        edit.ffmpeg("-i", self.rec, "-an", "-c", "copy", "-video_track_timescale", 30, coarse)
        self.assertEqual([number(p) for p in frames(self.make({"from": coarse, "in": 1.01, "out": 2, "speed": .5}))], [int(30.3 + i / 2) for i in range(59)])

    def test_clips_of_still_pictures_have_their_pictures_at_even_times(self):
        page = Image.new("RGB", (853, 481), "#ffffff")
        page.save(self.dir + "/page.png")
        new = self.make({"from": "page.png", "seconds": 1, "over": [{"cover": [0, 0, 853, 481], "from": .1, "to": .5, "fill": "#000000"}]}, fps=30)
        times = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries", "packet=pts_time", "-of", "csv=p=0", new], capture_output=True, text=True).stdout.split()
        self.assertEqual(sorted(round(float(t.strip(",")) * 30, 2) for t in times), list(range(30)))
        self.assertEqual([i for i, p in enumerate(frames(new)) if p.getpixel((900, 500))[0] < 50], list(range(3, 15)))

    def test_what_lies_beside_a_moving_view_does_not_shine_in(self):
        page = Image.new("RGB", (640, 480), "#000000")
        for x in range(180, 640, 2):
            ImageDraw.Draw(page).line((x, 0, x, 479), fill="#ffffff")
        page.save(self.dir + "/page.png")
        seen = frames(self.make({"from": "page.png", "seconds": 1, "view": [[0, [100, 100, 80, 60]], [.5, [104, 103, 76, 57]]]}, size=[640, 480]))
        self.assertLess(max(p.convert("L").getextrema()[1] for p in seen), 12)

    def test_a_cover_takes_the_colour_around_it(self):
        page = Image.new("RGB", (640, 480), "#ddeedd")
        ImageDraw.Draw(page).rectangle((300, 200, 400, 240), fill="#000000")
        page.save(self.dir + "/page.png")
        seen = frames(self.make({"from": "page.png", "seconds": .2, "over": [{"cover": [296, 196, 110, 50]}]}, size=[640, 480]))[2]
        self.assertTrue(near(seen.getpixel((350, 220)), (0xdd, 0xee, 0xdd), 3), seen.getpixel((350, 220)))

    def test_a_view_shows_nothing_beside_itself(self):
        page = Image.new("RGB", (640, 480), "#ff0000")
        ImageDraw.Draw(page).rectangle((200, 100, 299, 299), fill="#00ff00")
        page.save(self.dir + "/page.png")
        seen = frames(self.make({"from": "page.png", "seconds": .2, "view": [200, 100, 100, 200]}, size=[640, 480], background="#0000ff"))[2]
        self.assertTrue(near(seen.getpixel((320, 240)), (0, 255, 0), 20) and near(seen.getpixel((100, 240)), (0, 0, 255), 20))
        self.assertFalse(any(near(seen.getpixel((x, 240)), (255, 0, 0), 90) for x in range(640)))
        self.assertIn("would show more than it says", self.refused({"from": "page.png", "seconds": 1, "view": [[0, [0, 0, 640, 480]], [1, [200, 100, 100, 200]]]}))

    def test_a_box_can_carry_a_label(self):
        page = Image.new("RGB", (640, 480), "#ffffff")
        page.save(self.dir + "/page.png")
        seen = frames(self.make({"from": "page.png", "seconds": .2, "over": [{"box": [200, 200, 100, 40], "label": "Save", "color": "#c00000"}]}, size=[640, 480]))[2]
        self.assertTrue(any(near(seen.getpixel((x, 184)), (0xc0, 0, 0), 30) for x in range(195, 240)))
        self.assertTrue(near(seen.getpixel((250, 220)), (255, 255, 255), 10))

    def test_blurred_writing_cannot_be_read(self):
        page = Image.new("RGB", (W, H), "white")
        for y in range(80, 160, 20):
            ImageDraw.Draw(page).text((10, y), "account 4821 7730 1155 9024", fill="black", font=edit.ImageFont.load_default(18))
        page.save(self.dir + "/page.png")
        seen = frames(self.make({"from": "page.png", "seconds": .2, "over": [{"cover": [0, 70, 320, 100], "fill": "blur"}]}, size=[W, H]))[2].convert("L").crop((20, 90, 230, 150))
        low, high = seen.getextrema()
        self.assertLess(high - low, 60)   # of 255; what is left are soft clouds

    def test_texts_boxes_and_captions_are_there_only_in_their_time(self):
        with open(self.dir + "/words.srt", "w") as f:
            f.write("1\n00:00:01,000 --> 00:00:01,500\nfirst words\n\n2\n00:00:02,000 --> 00:00:02,500\n<i>second</i>\nwords\n")
        new = self.make({"in": 0, "out": 1.2, "over": [{"text": "Hello", "at": [10, 60], "size": 40, "back": "#ff0000", "from": .5, "to": 1, "fade": 0}, {"box": [200, 100, 60, 40], "from": 0, "to": .5, "fade": 0, "color": "#00ff00"}]},
                        {"in": 3, "out": 5}, captions="words.srt")
        seen, back = frames(new), (40, 90, 160)
        self.assertEqual([i for i, p in enumerate(seen) if near(p.getpixel((14, 80)), (255, 0, 0), 40)], list(range(15, 30)))
        self.assertEqual([i for i, p in enumerate(seen) if not near(p.getpixel((196, 120)), back, 40)], list(range(0, 15)))
        shown = [i for i, p in enumerate(seen) if not near(p.getpixel((160, 212)), back, 30)]
        self.assertEqual(shown, [*range(30, 45), *range(60, 75)])
        seen = frames(self.make({"in": 0, "out": 2}, captions={"file": "words.srt", "at": "middle", "size": 30, "back": "#ff0000"}))
        self.assertEqual([i for i, p in enumerate(seen) if any(near(p.getpixel((x, 120)), (255, 0, 0), 40) for x in range(100, 220))], list(range(30, 45)))

    def test_a_title_is_there_from_the_first_picture_and_can_stand_in_the_middle_at_any_height(self):
        seen = frames(self.make({"in": 0, "out": 2, "over": [{"text": "A title", "at": ["center", 100], "size": 30, "back": "#ff0000", "to": 1}]}))
        row = [x for x in range(W) if near(seen[0].getpixel((x, 104)), (255, 0, 0), 40)]
        self.assertTrue(row and abs(row[0] + row[-1] - W) < 6, row)
        self.assertFalse(near(seen[27].getpixel((160, 104)), (255, 0, 0), 40))   # but it fades away where it ends within the clip
        self.assertIn("\"at\" is", self.refused({"in": 0, "out": 1, "over": [{"text": "x", "at": "centre"}]}))

    def test_a_picture_and_a_second_video_can_lie_over_the_first(self):
        Image.new("RGBA", (40, 40), "#00ff00").save(self.dir + "/logo.png")
        new = self.make({"in": 0, "out": 2, "over": [{"image": "logo.png", "at": [270, 190], "fade": 0}, {"image": self.rec, "in": 6, "at": [0, 60], "from": 1, "fade": 0}]})
        seen = frames(new)
        self.assertTrue(all(near(p.getpixel((290, 200)), (0, 255, 0), 30) or i >= 30 for i, p in enumerate(seen)))
        self.assertEqual([number(p.crop((0, 60, 320, 240))) for p in seen[30:]], list(range(180, 210)))
        self.assertEqual([number(p) for p in seen], list(range(60)))

    def test_one_clip_can_fade_into_the_next(self):
        new = self.make({"from": "#000000", "seconds": 1}, {"from": "#ffffff", "seconds": 1, "dissolve": .5}, size=[320, 240])
        seen = [p.getpixel((160, 120))[0] for p in frames(new)]
        self.assertEqual(len(seen), 60)
        self.assertTrue(seen[29] < 5 and 80 < seen[37] < 180 and seen[50] > 250 and seen[30:46] == sorted(seen[30:46]), seen)

    def test_a_phone_video_that_was_turned_is_shown_upright(self):
        turned = self.dir + "/phone.mp4"
        edit.ffmpeg("-display_rotation", 90, "-i", self.rec, "-t", 1, "-c", "copy", "-an", turned)
        new = self.make({"from": turned})
        self.assertEqual(frames(new)[0].size, (240, 320))

    def test_a_phone_video_in_hdr_keeps_its_colours(self):
        page = Image.new("RGB", (W, H), "#ffffff")
        for i, c in enumerate(("#808080", "#c02020", "#2040c0")):
            ImageDraw.Draw(page).rectangle((i * 80, 0, i * 80 + 79, H), fill=c)
        page.save(self.dir + "/page.png")
        edit.ffmpeg("-loop", 1, "-t", 1, "-i", self.dir + "/page.png", "-vf", "scale=out_primaries=bt2020:out_transfer=arib-std-b67:out_color_matrix=bt2020nc:out_range=tv,format=yuv420p10le", "-r", 30,
                    "-c:v", "libx265", "-x265-params", "log-level=none", "-crf", 10, "-color_primaries", "bt2020", "-color_trc", "arib-std-b67", "-colorspace", "bt2020nc", self.dir + "/hdr.mov")
        seen = frames(self.make({"from": "hdr.mov", "out": .5}))[3]
        for x, c in ((40, (128, 128, 128)), (120, (192, 32, 32)), (200, (32, 64, 192)), (290, (255, 255, 255))):
            self.assertTrue(near(seen.getpixel((x, 120)), c), (x, seen.getpixel((x, 120))))

    def test_given_colours_come_out_as_given(self):
        for name, mode in (("logo.png", "RGBA"), ("page.png", "RGB")):
            Image.new(mode, (600, 400), "#1f7a8c").save(self.dir + "/" + name)
        seen = frames(self.make({"from": "#f0e6d6", "seconds": .5, "over": [{"image": "logo.png", "at": "middle", "width": 200}]}, {"from": "page.png", "seconds": .5, "over": [{"cover": [0, 0, 600, 100], "fill": "#c03050"}]}, size=[1280, 720]))
        for n, place, c in ((3, (20, 20), (0xf0, 0xe6, 0xd6)), (3, (640, 360), (0x1f, 0x7a, 0x8c)), (20, (640, 500), (0x1f, 0x7a, 0x8c)), (20, (640, 50), (0xc0, 0x30, 0x50))):
            self.assertTrue(near(seen[n].getpixel(place), c, 3), (n, place, seen[n].getpixel(place), c))
        with mock.patch.object(edit, "sheet") as made:   # and on the sheets, from which colours for covers are taken
            self.quiet("look", self.dir + "/new.mp4", self.dir + "/look")
        self.assertTrue(near(made.call_args[0][0][0][1].getpixel((10, 10)), (0xf0, 0xe6, 0xd6), 4))

    def test_hd_video_that_does_not_name_its_colours_keeps_them(self):
        Image.new("RGB", (1280, 720), "#2f8f6f").save(self.dir + "/page.png")
        edit.ffmpeg("-loop", 1, "-t", 1, "-i", self.dir + "/page.png", "-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p,setparams=colorspace=unknown:color_primaries=unknown:color_trc=unknown", "-c:v", "libx264", "-crf", 8, self.dir + "/plain.mov")
        self.assertEqual(edit.facts(self.dir + "/plain.mov")["video"].get("color_space", "unknown"), "unknown")
        self.assertTrue(near(frames(self.make({"from": "plain.mov", "out": .2}))[2].getpixel((600, 300)), (0x2f, 0x8f, 0x6f), 4))

    def test_sound_that_starts_later_than_the_picture_stays_in_its_place(self):
        late = self.dir + "/late.mov"
        edit.ffmpeg("-i", self.rec, "-itsoffset", 1, "-i", self.rec, "-map", "0:v", "-map", "1:a", "-c", "copy", "-t", 5, late)
        self.make({"from": late, "in": 0, "out": 3})
        mixed, old = self.mixed(), samples(self.rec)
        self.assertLess(level(mixed[:47000]), .001)
        self.assertLess(max(abs(a - b) for a, b in zip(mixed[60000:140000], old[12000:92000])), 2e-3)

    # ---------- using it
    def test_only_what_changed_is_made_again_and_what_is_no_longer_used_goes(self):
        def made():
            return {n: os.path.getmtime(self.dir + "/parts/" + n) for n in os.listdir(self.dir + "/parts") if n.startswith("clip-") and n.endswith(".mp4")}
        first, second = {"in": 0, "out": 1}, {"in": 2, "out": 3}
        self.make(first, second)
        before = made()
        new = self.make({"in": 0, "out": .5}, dict(second, note="moved forward"))
        after = made()
        self.assertEqual((len(before), len(after), len(before.items() & after.items())), (2, 2, 1))
        self.assertEqual([number(p) for p in frames(new)], [*range(15), *range(60, 90)])

    def test_a_picture_that_was_replaced_is_seen(self):
        for colour in ("#00ff00", "#ff0000"):
            Image.new("RGB", (60, 60), colour).save(self.dir + "/logo.png")
            new = self.make({"in": 0, "out": .5, "over": [{"image": "logo.png", "at": [100, 100]}]})
        self.assertTrue(near(frames(new)[3].getpixel((130, 130)), (255, 0, 0), 40))

    def test_a_few_clips_can_be_tried_with_their_sound(self):
        plan = self.plan({"in": 0, "out": 1}, {"in": 4, "out": 5}, {"in": 7, "out": 8, "dissolve": .2}, {"in": 9, "out": 10})
        self.quiet("build", plan, "--clip", "1-2")
        self.assertEqual([number(p) for p in frames(self.dir + "/preview.mp4")][:30], list(range(120, 150)))
        self.assertAlmostEqual(level(samples(self.dir + "/preview.mp4")[2000:46000]) / level(samples(self.rec)[194000:238000]), 1, places=1)
        self.assertEqual(len(frames(self.dir + "/preview.mp4")), 60)
        self.assertFalse(os.path.exists(self.dir + "/new.mp4"))
        with self.assertRaises(SystemExit):
            self.quiet("build", plan, "--clip", 4)

    def test_wrong_plans_are_refused_in_plain_words(self):
        self.assertIn("Unknown in a clip: zoom", self.refused({"in": 0, "out": 1, "zoom": 2}))
        self.assertIn("does not fit into a recording of 10", self.refused({"in": 9, "out": 12}))
        self.assertIn("There is no file", self.refused({"from": "nowhere.mov"}))
        self.assertIn("would be replaced", self.refused({"in": 0, "out": 1}, out=self.rec))
        shutil.copy(self.rec, self.dir + "/new.mp4")
        self.assertIn("was not made here", self.refused({"in": 0, "out": 1}))
        shutil.copy(self.rec, self.dir + "/preview.mp4")
        with self.assertRaisesRegex(SystemExit, "preview.mp4 would be replaced"):
            self.quiet("build", self.plan({"in": 0, "out": 1}, out="other.mp4"), "--clip", 0)
        os.remove(self.dir + "/new.mp4")
        self.make({"in": 0, "out": 1})
        self.make({"in": 0, "out": 2})   # its own video it may replace
        self.assertIn("no sound track 3", self.refused({"in": 0, "out": 1, "track": 3}))
        self.assertTrue(os.path.getsize(self.rec) > 10000)

    def test_no_file_of_somebody_else_is_ever_replaced_or_removed(self):
        holiday = self.dir + "/holiday.MOV"
        shutil.copy(self.rec, holiday)
        self.assertIn("would be replaced", self.refused({"from": "#0000ff", "seconds": 1}, out="holiday.MOV"))
        with open(self.dir + "/notes.txt", "w") as f:
            f.write("mine")
        self.assertIn("would be replaced", self.refused({"from": "#0000ff", "seconds": 1}, out="notes.txt"))
        for name in ("cuts-001.jpg", "cuts-002.jpg", "sheet-001.jpg"):
            Image.new("RGB", (320, 240), "#123456").save(self.dir + "/" + name)
        os.makedirs(self.dir + "/parts", exist_ok=True)
        for name in ("clip-abcdef123456.mp4", "clip-abcdef123457.mp4"):
            shutil.copy(self.rec, self.dir + "/parts/" + name)
        before = {n: os.stat(os.path.join(self.dir, n)).st_mtime_ns for n in ("holiday.MOV", "notes.txt", "cuts-001.jpg", "cuts-002.jpg", "sheet-001.jpg", "parts/clip-abcdef123456.mp4", "parts/clip-abcdef123457.mp4")}
        self.make({"from": "./parts/clip-abcdef123456.mp4", "out": 1}, {"from": "cuts-001.jpg", "seconds": 1})
        for command in (("check", self.dir + "/plan.json"), ("look", self.rec, self.dir, "--every", 5)):
            with self.assertRaisesRegex(SystemExit, "in the way"):
                self.quiet(*command)
        self.assertEqual({n: os.stat(os.path.join(self.dir, n)).st_mtime_ns for n in before}, before)

    def test_the_plan_tells_the_new_timeline_and_what_is_left_out(self):
        told = self.quiet("plan", self.plan({"in": 4, "out": 6, "note": "the demo"}, {"in": 1, "out": 2}))
        self.assertIn("| 1 | 0:02.00 to 0:03.00 | a recording's name.mov 0:01.00 to 0:02.00 |", told)
        self.assertIn("Left out of a recording's name.mov: 0:00.00 to 0:01.00, 0:02.00 to 0:04.00, 0:06.00 to 0:10.00", told)

    def test_the_sheets_show_each_picture_with_its_own_time(self):
        with mock.patch.object(edit, "sheet") as made:
            self.quiet("look", self.rec, self.dir + "/look", "--from", 2, "--to", 5, "--every", .5)
        shown = [(label, number(p.resize((W, H)))) for label, p in made.call_args[0][0]]
        self.assertEqual(shown, [("0:%04.1f" % (2 + i / 2), 60 + 15 * i) for i in range(6)])
        told = self.quiet("look", self.rec, self.dir + "/look", "--every", 5)
        self.assertIn("length 0:10.0", told)
        self.assertIn("sound track 0", told)
        self.assertEqual([n for n in os.listdir(self.dir + "/look") if n.endswith(".jpg")], ["sheet-001.jpg"])
        self.quiet("look", self.rec, self.dir + "/look", "--every", .25)
        self.assertEqual(len([n for n in os.listdir(self.dir + "/look") if n.endswith(".jpg")]), 3)
        self.quiet("look", self.rec, self.dir + "/look", "--every", 5)   # no sheets stay behind from before
        self.assertEqual([n for n in os.listdir(self.dir + "/look") if n.endswith(".jpg")], ["sheet-001.jpg"])

    # ---------- what is written and said
    def test_writing_gets_one_row_for_as_long_as_it_stays_in_its_place(self):
        page = [["0", ".1", ".5", ".2", ".05", "a@example.com"], ["0", ".5", ".1", ".1", ".05", "Menu"]]
        later = [["1", ".1005", ".5", ".2", ".05", "a@example.com"], ["1", ".5", ".8", ".1", ".05", "Menu"]]
        self.assertCountEqual(edit.spans([([(3, ""), (7, "")], page + later)], 1000, 500, 20),
                         ["0:03.00\t0:20.00\t100\t250\t200\t25\ta@example.com", "0:03.00\t0:07.00\t500\t50\t100\t25\tMenu", "0:07.00\t0:20.00\t500\t400\t100\t25\tMenu"])

    @unittest.skipUnless(edit.mac("read", input=""), "needs macOS 26 and Swift")
    def test_small_private_writing_is_found_with_its_time_and_place(self):
        page = Image.new("RGB", (1280, 720), "#f7f7f7")
        ImageDraw.Draw(page).text((700, 300), "Orders", fill="#333333", font=edit.ImageFont.load_default(40))
        shown = page.copy()
        ImageDraw.Draw(shown).text((24, 690), "jane.doe@example.com", fill="#666666", font=edit.ImageFont.truetype(edit.FONTS[0], 13))
        rec = os.path.join(self.dir, "screen.mov")
        self.record(rec, [(page, 60), (shown, 60), (page, 60)])
        self.quiet("look", rec, self.dir)
        rows = [r.split("\t") for r in self.read("writing.tsv").splitlines()]
        found = [r for r in rows if r[6] == "jane.doe@example.com"]
        self.assertEqual([r[:2] for r in found], [["0:02.00", "0:04.00"]])
        for cover in ([], [{"cover": [0, 670, 200, 50], "fill": "#f7f7f7"}]):
            plan = self.plan({"from": rec, "over": cover}, private=["Jane.Doe@"])
            self.quiet("build", plan)
            told = self.quiet("check", plan)
            self.assertEqual(("PRIVATE and still to be read: jane.doe@example.com, 0:02.00 to 0:04.00 (clip 0)" in told, "none of it can be read" in told), (not cover, bool(cover)), told)
        x, y, w, h = map(int, found[0][2:6])
        self.assertTrue(14 <= x <= 26 and 684 <= y <= 698 and 120 <= w <= 160, found)

    @unittest.skipUnless(edit.mac("read", input=""), "needs macOS 26 and Swift")
    def test_every_word_has_its_time_and_quiet_places_come_from_the_sound(self):
        subprocess.run(["say", "-o", self.dir + "/a.wav", "--data-format=LEI16@24000", "Open the settings."], check=True)
        edit.ffmpeg("-i", self.dir + "/a.wav", "-f", "lavfi", "-i", "anullsrc=r=24000:d=1.5", "-i", self.dir + "/a.wav", "-filter_complex", "[0][1][2]concat=n=3:v=0:a=1", self.dir + "/twice.wav")
        self.quiet("listen", self.dir + "/twice.wav", self.dir)
        rows = [r.split("\t") for r in self.read("words.tsv").splitlines()[1:]]
        self.assertEqual([r[2].lower().strip(".") for r in rows if r[2] != "(quiet)"], ["open", "the", "settings"] * 2)
        self.assertTrue(any(float(b) - float(a) > 1.3 for a, b, w in rows if w == "(quiet)"), rows)
        words, still = [[(float(a), float(b)) for a, b, w in rows if (w == "(quiet)") == q] for q in (False, True)]
        self.assertFalse([(w, q) for w in words for q in still if min(w[1], q[1]) - max(w[0], q[0]) > .02])   # no word reaches into a quiet place
        self.assertIn("Open the settings.", self.read("words.srt"))

    def test_whisper_is_used_where_the_mac_cannot_do_it(self):
        tool = self.dir + "/whisper"
        with open(tool, "w") as f:
            f.write("#!/bin/sh\nwhile [ $# -gt 1 ]; do [ $1 = --output_dir ] && out=$2; shift; done\necho '{\"segments\": [{\"words\": [{\"start\": 0.5, \"end\": 0.9, \"word\": \" Hola\"}]}]}' > \"$out/sound.json\"\n")
        os.chmod(tool, 0o755)
        with mock.patch.object(edit, "mac", return_value=None), mock.patch.object(edit.shutil, "which", lambda n: tool if n == "whisper" else None):
            with mock.patch.dict(os.environ, HOME=self.dir), self.assertRaisesRegex(SystemExit, "--fetch"):   # never a big download by itself
                self.quiet("listen", self.rec, self.dir)
            self.assertIn("heard by Whisper\n0:02.5  Hola", self.quiet("listen", self.rec, self.dir, "--from", 2, "--language", "es", "--fetch"))
            with open(self.dir + "/words-from-2.srt", "a") as f:
                f.write("corrected by hand")
            self.quiet("listen", self.rec, self.dir, "--from", 2, "--fetch")
        self.assertIn("corrected by hand", self.read("words-from-2-before-1.srt"))
        self.assertNotIn("corrected by hand", self.read("words-from-2.srt"))
        self.assertIn("2.50\t2.90\tHola", self.read("words-from-2.tsv"))

    def test_the_check_names_the_clip_that_is_black_or_silent(self):
        self.make({"in": 0, "out": 2}, {"from": "#000000", "seconds": 9}, {"in": 2, "out": 3})
        told = self.quiet("check", self.dir + "/plan.json")
        self.assertIn("pictures: 360, planned 360\n", told)
        for what in ("black: 0:02.0 to 0:11.0", "nothing moves: 0:02.0 to 0:11.0", "silent: 0:02.0 to 0:11.0"):
            self.assertRegex(told, what + r" \(clip 1, a colour\)")
        self.assertTrue(os.path.exists(self.dir + "/cuts-001.jpg"))


if __name__ == "__main__":
    unittest.main()
