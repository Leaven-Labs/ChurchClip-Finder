# What's new

## 0.1.0

From sermon to YouTube without leaving the app: send your finished clips and the full sermon to your church's own channel, now or on a schedule, and see how they do. The first time, someone sets up a free Google project for your church; Settings → YouTube walks you through it.

- **Send to YouTube:** connect your channel, then send a finished clip now or schedule its release. You can send the full sermon too, with your own thumbnail. You're in control: nothing is sent until you confirm it.
- **YouTube results:** see views, likes and comments for the videos you sent, and how many views each had in its first 7 days. For first-week views, turn on YouTube Analytics once: Settings → YouTube shows how.
- **Privacy and terms:** a page, linked everywhere, says what stays on your computer and what doesn't. You agree to it before connecting YouTube. Disconnecting ends the app's access at Google and deletes what YouTube told the app.
- **Follow along:** play a clip and its transcript opens, with each word lit up as the pastor says it.
- **Watch it work:** while clips are being found, crop marks move along the sermon, and a play button lights up for each clip that has been checked.
- **A little ceremony:** new clips are dealt out, best first, the first time you open them, and crop marks close around a clip you approve. All of this is off when your computer is set to reduce motion.

## 0.0.2

Make clips that look like your church: choose the shape, the framing and the caption look, and see each clip before you make it. You can also make a clip yourself from the transcript, and look again at clips that were left out.

- **Run again:** a button by the run details lets you find clips again with any model that is ready, for that run only. Your earlier clips and decisions stay.
- **One list of clips:** the review page now combines every run of a sermon. A moment that more than one run found is shown once ("Found twice"), with its other cuts folded under it, and a moment you rejected stays rejected. Show one run with the filter.
- **How it came together:** each run says in plain sentences what the app did and how long it took.
- **Second chance:** clips the checks or the ranking left out are listed as "Worth a look", "Needs a fix" and "Couldn't use", with the reason in plain words. Too short, too long or in a part marked not to clip: you can approve it anyway. A clip that raises something without the pastor's whole answer can't be approved: use **Include the answer**, which says how long the clip will become, or nudge it. **Reset** takes a nudged clip back to how it was found.
- **Exports follow the sermon:** MP4s, vertical clips and the cut list now include every approved clip, in sermon order, in a new folder named for the sermon and its number. Folders from earlier exports are left alone. On the command line, `churchclips export --run` still exports one run, into the older folder name.
- **Run and model in the cut list:** the JSON and CSV now list, for each clip, the run and model it came from.
- **Caption fixes stay with their own sentences:** if you nudge a clip after fixing its captions, your fixes are kept aside and come back when the clip has those sentences again.
- **Easier to use:** the review page's left column scrolls, moments are numbered 1, 2, 3 down the list, and the page fits a phone.
- **Make your own clip:** pick the first and last sentence in the transcript (Find jumps to a word), see the length and any problem, play it, give it a title, and make it. It shows first, marked **Yours**, until you decide, and **Remove** takes it out again. The same checks apply, and nothing is approved for you. It isn't in a single run's view or in `churchclips export --run`.
- **Get a cold read:** on a clip you made or nudged, hear how a first-time listener takes it. It is advice only. With Claude as the model, the clip, the sermon's main idea and the part around it are sent to Anthropic.
- **Who made it:** the cut list has a new `made_by` column, "finder" or "person".
- **Say when something fails:** a short message at the bottom of the page, instead of nothing.
- **Share-ready clips in any shape:** 9:16, 4:5, 1:1 or 16:9. Drag the window or move it with the arrow keys, zoom in up to twice as close, and see a note when that will look soft.
- **Caption looks:** Classic, as before, plus Bold, Clean, Boxed and Warm, each with its own font. Change the size, position, font, colours, what's behind the text, how the spoken word stands out, words at a time and ALL CAPS, for one clip or saved as your church's look. A note says when the text may be hard to read.
- **Your church's look and fonts:** Settings has a Caption look card to choose the look every clip starts from, rename or remove saved looks, and add your own TTF or OTF font.
- **See it before you make it:** a live preview drawn exactly like the finished clip, and **Play a draft** for a quick moving version. A made clip says when it has changed since.
- **No mix-ups between tabs:** approving or changing a clip that changed in another tab is refused, and the card shows it as it is now.

## 0.0.1

Much less waiting: on an M2 Max Mac, a 20-minute sermon now goes from video to clips in about two and a half minutes with the built-in Gemma 4 E4B model. It used to take about nine.

- **Faster transcription:** English sermons now use NVIDIA's Parakeet speech model. It takes about 20 seconds for a 20-minute sermon on an M2 Max Mac. On Windows it runs on the processor, with no graphics card needed. The first sermon downloads the new model once (2.5 GB on a Mac, 0.7 GB on Windows).
- **Fewer missed words:** when the speech model skips over a passage, the app now listens to that part again.
- **Choose your speech model:** Settings → Speech lets you pick the model, download it ahead of time, and list names to listen for. Whisper is still there, for other languages too, and now uses the Mac's graphics chip.
- **Faster clip finding on Apple Silicon:** the built-in Gemma 4 E4B takes about 2 minutes a sermon on an M2 Max, down from almost 4. If you already have that model, press **Add speed-up** (99 MB) on the AI models page to get all of it.
- **Fixed:** the AI models page no longer disappears while a model downloads.

## 0.0.0-alpha

The first test release, for a few churches to try. Expect rough edges, and tell us what you find.

- **Add a sermon:** drag a sermon video onto the window, or pick one from Movies (Videos on Windows). The app transcribes it on this computer, word by word, then finds clips.
- **Finding clips:** a language model reads the transcript and proposes 20–60 second moments that stand on their own. Code checks every proposal: a whole thought, a setup with its answer, no clip that starts mid-sentence. You choose which to keep.
- **Your choice of model:** a built-in model that runs on this computer (the app recommends one for its memory), LM Studio on this computer or another on the network, or Claude through an Anthropic Console account. Only the transcript's text ever leaves the computer, and only to Claude if you choose it.
- **Review:** play each clip, approve or reject it with a reason, and nudge its start or end by a sentence.
- **Vertical clips (9:16):** captions a few words at a time with the spoken word lit, the clip's title, an end card, even volume, and framing that follows the speaker as they move.
- **Export:** a cut list (JSON and CSV), the clips as MP4s, and the vertical versions.
- **Learning your taste (optional):** the finder can learn from your approvals and rejections on other sermons. Your decisions are kept on this computer. If Claude finds your clips, up to 5 clips you approved, and 5 you rejected with your reasons, are sent to Anthropic as examples.
- **Updates:** the app tells you when a new version is out (you can turn this off in Settings).

The app never posts anything. A person chooses every clip.
