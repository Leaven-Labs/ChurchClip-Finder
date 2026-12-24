# Send to YouTube: clips and the full sermon, now or on a schedule

> **Changed on 2026-12-24, after reading YouTube's developer policies.** These replace what is said below:
> Disconnect ends access at Google and deletes YouTube's data; each app has its own Google project, never
> Stream Scheduler's; people agree to the privacy policy and terms before connecting; the channel and its
> videos' links show only on the app's own computer; the sign-in is checked about once a week.

Status: **approved on 2026-12-23**, with the wording changed to say that the user is in control of
their videos and data. Nothing here is built yet.

Marks: **[Asked]** the user asked for it or decided it. **[Proposed]** a call made while writing
this; change any of them.

## Why

A person approves clips here, then has to upload each one to YouTube by hand. They should be able
to upload from the app and schedule the release [Asked]. The aim, as we read it: line up a week of
clips in one sitting [Proposed].

**Success:** a media volunteer sends three finished clips, each with its own release time, without
opening YouTube Studio.

**It fails, even if it works, when:** a video goes out that nobody confirmed; an old version of a
clip is sent; the same clip goes up twice by accident; a sign-in ends up in a file or a log.

**Not in this release:** Facebook and Instagram; a pastor approval step; changing or cancelling a
release from the app (YouTube Studio does that); more than one channel; playlists and tags; linking
clips to the full sermon; AI-written descriptions; uploads from the command line.

## Approaches

| Way | Trade-off |
|---|---|
| **1. Copy Stream Scheduler's sign-in and keychain code into this app** | Quickest, and each app stands alone; a sign-in fix is made twice. **Picked [Asked]** |
| 2. A shared Leaven Labs package | Fixed in one place, but Stream Scheduler must change and be retested before this release |
| 3. Hand the video to Stream Scheduler | One sign-in, but every church needs both apps, and it can't upload yet either |

## Rules that change

These edits to `CLAUDE.md` are part of the first pull request.

- **Rule 4** becomes: "**The user is in control.** A person chooses every clip, and nothing is sent anywhere until a person confirms that
  one video, seeing the channel, title, visibility and release time. The app never sends on its own."
- **Rule 7** becomes: "**The user controls their videos and data.** Videos stay on their computer
  unless they send one to their own YouTube channel. Only transcript text may go to a cloud LLM, and
  only when they have chosen a cloud provider."
- The opening line "Uploading and posting stay out" becomes: "Uploading to YouTube is in; other
  platforms stay out until the roadmap says so."
- **Secrets** gains: "The YouTube client secret and refresh token live only in the system keychain."

`ROADMAP.md` moves YouTube out of Later. The question of whether the pastor wants a say first stays
open there.

## Connecting a channel

A new **YouTube** tab in Settings holds a guide adapted from Stream Scheduler's: Google Cloud
project, YouTube Data API v3, sign-in screen, branding, publish, client, sign in.

- **Already using Stream Scheduler?** Use the same Google project and start at "create a client":
  make a second Desktop client for this app. [Proposed]
- **The browser:** sign-in opens in the computer's own browser, because Google refuses sign-ins
  inside an app window. It uses PKCE, a one-time `state`, and a listener on 127.0.0.1 only while
  signing in. It must be done on the computer running the app.
- **Permissions:** `youtube.upload` and `youtube.readonly` (for the channel's name). This is
  narrower than Stream Scheduler's. If either was unticked at Google, say so and ask again. [Proposed]
- **Stored:** client secret and refresh token in the keychain, under this app's own name, with no
  fallback to a file. Client id, channel id and channel name in the config file. Access tokens stay
  in memory.
- **Disconnect** deletes this app's saved sign-in. It must **not** revoke access at Google: a
  revoke covers the whole Google project and could sign Stream Scheduler out too. The page links to
  Google's permissions page and says this.
- The guide says that a project left in Testing loses its sign-in every 7 days, and that videos
  over 15 minutes need a phone-verified channel.
- **Your usual description** (optional) is saved here and starts every description. [Proposed]

## Sending a clip

A **Send to YouTube** button appears in an approved clip's share-ready section once its file is made.

```
SEND TO YOUTUBE                      Bethany Lutheran Church
Title        [ Grace runs toward you                      ]
Description  [ Sundays at 9 and 11 ...                    ]
Made for kids?   ( ) Yes  ( ) No
Who can see it   (•) Private ( ) Unlisted ( ) Public ( ) Schedule
Release      [ 2027-01-05 ] [ 12:00 ]  Central Time
[ Review and send ]
        |
"Send 'Grace runs toward you' to Bethany Lutheran Church?
 It goes public on Tuesday, January 5 at 12:00 PM Central."
[ Send it ]  [ Back ]
```

- **Blocked** when the clip isn't approved, its file is missing, or it has changed since it was made
  ("Make it again first"). The server checks this again when Send it is pressed, along with the
  channel and the details shown. If any differ, nothing is sent and the page shows them as they are.
- **The file can't change under it.** Its size and modified time are taken when confirming and
  checked at the start of the upload. A clip can't be remade while it is waiting or being sent.
- **Sent before:** warn with the earlier title, date and link, and require "Send another copy".
- **Title** starts as the on-screen title. At most 100 characters; a description at most 5,000;
  neither may contain `<` or `>`.
- **Made for kids** has no preset answer the first time, then remembers the last one. [Proposed]
- **Visibility** starts at Private. [Proposed]
- **Schedule** uploads as private with a release time (`publishAt`); YouTube does the release, so the
  app can be closed by then. Times use this computer's time zone, which is named on the page, and
  must be at least 15 minutes ahead. The time is checked again when the upload starts: if it has
  passed while waiting, nothing is sent and the person is asked for a new one. [Proposed]
- YouTube decides what counts as a Short. The app sends the file as it is.

## Sending the full sermon

Its own card on the sermon page [Asked], with the same form and confirm step.

- It sends the original video the person added, unchanged, never the browser preview copy. The card
  shows its length and size.
- If the file is missing, the card says so. Its size must match the one recorded when the sermon was
  added, so a different video saved at the same path isn't sent.
- An optional JPG or PNG thumbnail, up to 2 MB (Stream Scheduler's limit). It is set after the
  upload; if YouTube refuses it, the video still counts as sent and the note says why. [Proposed]
- It works whether or not any clip is approved.

## While it uploads

- Uses YouTube's resumable upload, reading the file in pieces, so a large sermon never fills memory.
- One upload at a time; others wait and say "Waiting". [Proposed]
- Shows a progress bar and **Cancel**. Once YouTube has the whole file, Cancel is gone.
- After a dropped connection or a server error it asks YouTube how much arrived and carries on from
  there, waiting longer between tries. It gives up after 10 minutes without progress. [Proposed]
- Resuming works while the app is open. The upload address works like a key, so it is kept in memory
  and never stored or logged. Closing the app window during an upload asks first.
- If the app stops part-way, the next start marks that upload "Didn't finish. Check YouTube Studio
  before sending it again", because YouTube may already have the whole file.
- **Never retried blindly:** if it is unknown whether YouTube finished, the app asks YouTube about
  the same upload. It never starts a second one on its own.
- When done: "Sent. Goes public Tuesday, January 5 at 12:00 PM", with **Open on YouTube** and **Open
  in YouTube Studio**. YouTube may still be processing. The app shows what was sent and doesn't
  follow later changes made in YouTube Studio.
- Plain messages for: sign-in expired (with Reconnect), daily upload limit reached, no channel, title
  refused, no internet.

## Data

A new `uploads` table (migration 0012): what it is (clip or sermon), sermon, clip, channel id and
name, title, description, visibility, release time in UTC, made for kids, the clip's fingerprint,
status (waiting, sending, sent, failed, cancelled, unfinished), YouTube video id, message, and times.
No secrets.

Removing a clip or a sermon here removes its record; the page says that the video stays on YouTube.
Neither can be removed while its upload is waiting or being sent. [Proposed]

## What YouTube allows

Read on 2026-12-23 from the API's own description
(`https://youtube.googleapis.com/$discovery/rest?version=v3`, revision 20261222):

- "Videos uploaded from unverified API projects are not restricted to private viewing mode."
- 100 uploads a day per project by default, counted separately from other calls.
- A release time can be set only on a private video.
- If visibility is left out, YouTube makes the video **public**. The app must always send it.

Older guides describe a lock to private; a search of Google's revision history dates its end to
November 2, 2026. The page itself couldn't be opened from here. If YouTube answers with a visibility
other than the one asked for, the app must say so.

## Testing

- No network in tests: a fake YouTube stands in, and an in-memory keychain replaces the real one.
- Sign-in: wrong `state`, access refused, a missing permission, an expired sign-in, no channel.
- Upload: pieces, resume from what arrived, lost answer after the last piece, expired token part-way,
  cancel, giving up, one at a time.
- Every block above, enforced by the server and not only by the page: unapproved, changed, missing or
  swapped file, no confirmation, past release time, sent before.
- Visibility is in every request. Secrets, tokens and upload addresses never reach the database, the
  config file or the log, including when an error is logged.
- Migration up and down with existing data. The packaged self-test checks that the keychain library
  is included on both Mac and Windows.
- **By hand, before release:** on the Mac and on Windows, with a real channel: connect, send a private
  clip, schedule one, send a sermon over 15 minutes with the internet dropped part-way, and reconnect.
  This can't be done in CI or a cloud session.

No prompt, ranking or validator changes, so no eval run is needed.

## Order of work

1. **Connect and send clips**, with the rule changes, uploads table, and packaging.
2. **The full sermon**, with its thumbnail.

Each is its own pull request. Both update the changelog. The first also updates `README.md`,
`ROADMAP.md` and the wording below.

## Wording: you're in control

The app and website say that the user is in control of their videos and data [Asked], and say
plainly what goes where. Exact wording [Proposed]:

| Where | Today | New |
|---|---|---|
| Website, under the download | "No account with us, and your video never leaves your computer." | "No account with us. You're in control of your videos and data: they stay on your computer unless you choose to send them." |
| Website, "You stay in charge" | "The app makes the files. You choose every clip, and decide where and when it goes." | "You choose every clip, and decide where and when it goes. Send it to your own YouTube channel now, schedule it, or keep it on your computer." |
| AI models page | "The video never leaves this computer." | "You're in control of your videos: finding clips never sends them anywhere." The sentence after it, about the transcript and Claude, stays. |
| Export card | "Exports stay on this computer." | "Exports are saved on this computer. You decide where they go." |
| YouTube settings | (new) | "You're in control. Nothing is sent to YouTube until you confirm it, one video at a time." |

## Left to the builder

Module layout, the upload piece size, exact retry timings, how the form opens on the page, and the
wording of messages not quoted here. `keyring` is a new dependency; the HTTP library already in the
project should do for the rest. Note the source of copied code; both projects are MIT licensed.
