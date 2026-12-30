# Open Cue Player — prototype 0.18.9

A simple, free cue player for theater, cabaret and schools.
Space fires the next cue, Shift+Space fades out what's playing and fires
the next cue, Esc stops everything, and Backspace takes back the last GO or
STOP for 5 seconds. Audio and video cues, fades,
drag-to-trim on the waveform, markers, group cues with a Timeline window,
auto-follow, and a picker for each cue's output or screen.

Runs on Linux, macOS and Windows. Downloads for every version are on the
[Releases page](https://github.com/JPP-NYC/open-cue-player/releases/latest):
the Linux zip, `OpenCuePlayer-…-mac.zip` and `OpenCuePlayer-…-windows.zip`.
Linux is the most tested; the Mac and Windows versions are new (see
"Install" below).

## New in 0.18.9: color themes

- **Twelve color themes** besides Dark, Booth and High contrast. Dark ones:
  Dracula, Nord, Gruvbox Dark, Tokyo Night, Catppuccin Mocha, Solarized Dark.
  Light ones: Catppuccin Latte, GitHub Light, Solarized Light, Rosé Pine Dawn,
  Matcha Zen, Frostbyte.
- **View ▸ Look ▸ Browse Themes** (or **Themes…** at the right of the menu bar)
  shows a picture of each. A click puts it on right away; **Back to …** returns
  to the look you had. Cues play on, and GO and Esc keep working meanwhile.
- GO is green, STOP red, playing blue, fading orange and standby yellow in
  every theme. The light themes are bright: for rehearsals and daylight, not
  a dark booth.
- For developers: a theme is eleven colors in `opencue/palettes.py`, and the
  app works out the rest. `tests.test_core` checks that each can be read.

## New in 0.18.8: volume points on a cue's volume line

- An audio cue's white volume line can now go up and down **between** the fade
  in and the fade out, like the gain line on a region in Ardour or Mixbus: to
  bring a song down under an announcement and back up, or to swell a part.
- **Double-click the white line** to add a volume point there. It goes on the
  line where it already is, so nothing changes until you move it. Or
  **right-click** the waveform ▸ **Add volume point here**. Double-clicking away
  from the line still plays from that spot.
- **Drag a point up or down** for its level, **left or right** to move it. Its
  level and time show while the mouse is on it. Hold **Shift** for fine steps.
  A point never moves past the points on either side of it.
- **A region, as in Mixbus:** drag the **line between two points** up or down
  and both points move together, so the ramps on either side follow. With four
  points, the middle stretch is the region's volume: drag it down to duck the
  song under an announcement, back up to bring it in. **Right-click ▸ Add a
  volume region here** puts the four points in at once (flat, so nothing
  changes until you drag the middle stretch); right-click between two markers
  ▸ **Add a volume region between the markers around here** fits it between
  them. Drag the inner points left or right to make the ramps longer or
  shorter.
- **Double-click a point** to type its exact level (dB) and time, or to delete
  it. **Right-click a point** ▸ **Delete this volume point**; right-click
  anywhere ▸ **Delete all volume points**.
- The top of the waveform is the cue's own **Level** (0 dB), the bottom is
  silent: a point goes from the cue's level down to silent. To make a part
  louder than the rest, raise the Level and pull the other points down.
- Between two points the level goes in a straight line. Before the first point
  and after the last one it stays where that point is. The fades still work on
  top, and the white squares sit on the line. Where the points' own line isn't
  what's heard (inside the fades, past the trims), it's drawn faintly.
- Points belong to the music: moving the trims, sliding the excerpt or
  playing from the middle doesn't move them. A vamp loop follows them too, and
  **Reverse** turns them around with the sound.
- If the cue is playing (▶ Play), you hear a change while you drag. Show Mode
  locks the points, Ctrl+Z takes them back, Copy / Paste / Duplicate keep them.
- A group's timeline draws each cue's volume line (thin, with dots). The
  points are set in the cue's own waveform for now: click the bar. Audio cues
  only for now (not a video's sound).

## Fixed in 0.18.8: a cue dragged onto a shared row

- In a group's timeline, a cue dragged onto a row shared with other cues could
  land in the wrong place in the cue list when a delay had been typed in (the
  timeline and what played were right). The whole row now goes in time order
  in the list as the cue joins it. Thanks to Mike Zilinskas (zilinskas on
  GitHub), PR #39.

## New in 0.18.7: several cues on one row, fades and level right in a group's timeline

- In a group whose cues start together, **several cues can share one row**
  of its timeline (the cue panel and the Timeline window), one after the
  other, like clips on a track in an audio editor. A bit repeated ten times
  is one row of ten bars, not ten rows. Each bar on a shared row shows its
  cue's number and name, and the names column says how many cues the row has.
- **Ctrl+D (Duplicate) and Ctrl+V (Paste)** put the copy on its original's
  row, right after it, when there's room there. When there isn't (another
  cue already follows the original), the copy gets a row of its own, just
  under.
- **Drag a cue up or down** onto another row to put it there: the row lights
  up when there's room for it, red when it would overlap a cue there (then
  it goes back where it was). Drag it **below the last row** for a row of its
  own, at the bottom. Right-click ▸ **Give it a row of its own** does the
  same, just under the row it was on. In the cue list, the cue moves next to
  its new row-mates, in time order.
- Cues on one row **never overlap**: a cue dragged, trimmed by its edges or
  nudged with ← / → stops against the ones before and after it. Sounds that
  overlap (an echo) go on separate rows. A cue whose delay is typed in so
  that it overlaps another is drawn on a row just below.
- Rows are only how the timeline looks: every cue still starts at its own
  time after GO, and each one keeps its own fades, level, trims and markers.
  Shows saved before 0.18.7 open with one cue per row, as before. Playlists
  keep one row per cue.
- **Fades right on the lanes**, as in a cue's own waveform: the **white
  squares** at the top of a bar (on the bar under the mouse and the one picked)
  set where its fade in ends and its fade out starts. They snap to the other
  cues, so a fade out can start exactly where the next cue comes in (a
  crossfade); hold Shift for fine steps. The fades are drawn with the cue's
  fade shape.
- **Right-click a lane** for its **Level** (a slider, heard at once if it's
  playing) and its **Fade shape** (Smooth, Linear, S-curve, Equal power). The
  bar says its level when it isn't 0 dB.
- **Ctrl+drag a bar** (⌘+drag on a Mac) to slide the sound inside it: the bar
  stays where it is, same length and fades, and a different part of the file
  plays, never past its start or end.
- Markers and the vamp are still set in the cue's own waveform: click the bar.
  Show Mode locks all of this, and Ctrl+Z takes it back.

## Fixed in 0.18.7: the meter over the STANDBY box

- The window could open narrower than its top row needs (GO … UNDO, the
  NOW PLAYING and STANDBY boxes, the meter), and the meter was drawn over
  the STANDBY box until the window was resized. It now opens wide enough,
  with a little room to spare (never wider than the screen), and widens when
  the meter does (a sound card with more outputs) or the text gets bigger.

## New in 0.18.6: VIDEO OUT, clearer groups, Check for Updates

- **VIDEO OUT** (Mac only for now): a box at the bottom right shows a small
  copy of the picture on the video screen, fades and black included. Choose how
  often it is copied, from every 10 seconds to Live, or switch it Off.
- **Unplugged screens:** a banner says when a screen that video cues use was
  disconnected.
- **Groups in the cue list** are easier to see: shaded rows, indented cues, and
  a bracket that ends under the group's last cue, in the group's color if it has
  one.
- **Help ▸ Check for Updates** (on a Mac: in the Open Cue Player menu) says if
  there is a newer version and how to get it. It only looks when you ask.
- **Mac menus:** started with `./run.sh`, the first menu is now called "Open Cue
  Player" instead of "Python". Settings and Quit are in that menu and in File.

Fixed:

- A group's name lost its bold after the group had played.
- **Pasting a Stop, Fade, Memo, Wait, Start or Devamp cue** (Ctrl+V) while a cue
  inside a group is selected puts it right after the group. It used to land in the
  group, which never runs those cues.
- **Duplicating cues picked in different groups** (Ctrl+D) keeps each copy in its
  own group. They used to land together in the last one.
- **Copy, Paste and Duplicate with a group in both the cue panel and the Timeline
  window** act on the lane picked last, and it's highlighted in both. They could
  act on one picked earlier in the other view.
- **Reverse** (new in 0.18.5) keeps the peaks of a recording that goes above full
  scale: its reversed copy is a WAV file instead of FLAC. It used to come out
  distorted, even on a cue that's turned down.

For people who build the app: the jobs that make the downloads can now only read
the repository; only the last one, which adds the zips to the release, can change
it. The menus are now tested on Windows and a Mac too.

## New in 0.18.5: Space plays and stops while editing, Reverse

- **Space plays, Space stops** while editing: with "GO stays on the cue" on
  (File ▸ Settings ▸ Stand by, on to begin with), GO on the cue that's playing
  stops it (a 0.1 s fade). Press it again to play it again. In Show Mode, GO is
  GO: it fires and moves on, as always.
- **Reverse** (right-click an audio cue in the list, its lane in a group's
  timeline, or its waveform): the cue plays **backwards**. The part between
  its trims is written backwards to a new file (`<name>-reversed.flac`, in the
  show's media folder; for a show not saved yet, in the app's own folder until
  you save). The original file is never changed, and **Ctrl+Z** goes back.
  Fades, level and delay stay; markers and the vamp are mirrored; the name
  gets "(reversed)". Reverse again plays it forwards. Tip: Ctrl+D first to
  keep a forward copy too.

## New in 0.18.4: Shift+wheel, right-click Copy / Paste, GO that stays while editing

- **Shift+wheel slides left and right**, **Ctrl+wheel zooms**, everywhere
  there's a timeline: a group's timeline (cue panel and Timeline window) and a
  cue's waveform.
- **Right-click a lane** in a group's timeline, or a cue's waveform: Copy,
  Paste after it, and Duplicate that cue (Paste and Duplicate are locked in
  Show Mode, Copy isn't). A lane's menu also has "Play this cue".
- New setting, File ▸ Settings ▸ Stand by: **"While editing (not in Show
  Mode), GO plays the cue at the marker and the marker stays on it."** Space
  then plays the cue you're trimming again and again, and the marker doesn't
  move on when it ends either. In Show Mode GO always moves on. **On to begin
  with** (edit mode means edit mode): untick it to have GO move on while
  editing too, as before.

## Fixed in 0.18.4: copy the lane you're working on

- In a group's timeline (the cue panel or the Timeline window), **dragging a
  lane highlights it** but leaves the group selected in the cue list. Ctrl+D
  then duplicated the whole group into a new one. Now Ctrl+C, Ctrl+V and
  Ctrl+D act on the **highlighted lane**: the copy goes in the same group, the
  group's timeline stays on screen, and the copy is highlighted there, ready
  to drag or nudge. Ctrl+D again copies the copy, end to end.
- Clicking the group's own row in the cue list clears the highlight, so
  Ctrl+D there still duplicates the whole group.

## New in 0.18.3: Copy, Paste and Duplicate cues

- **Ctrl+C** copies the selected cue(s), **Ctrl+V** pastes them after the
  selected cue (in its group, if it's in one), **Ctrl+D** duplicates without
  touching what was copied. Also in the Edit menu and the right-click menu.
- A copy keeps everything: the file, the trims, fades, level, markers, color
  and notes. It gets a new number, and no hotkey or MIDI trigger, so one key
  never fires two cues. A copied group comes with copies of its cues.
- **Loops and echoes in a group:** a copy of a cue in a group that starts all
  together lands **right where the original ends**, so Ctrl+D a few times
  makes a loop of that piece. Slide a copy back over the original for an echo:
  give each copy a little less level than the one before (e.g. 0.3 s later at
  −6 dB, 0.6 s later at −12 dB). Copies in the same group play together; they
  never fade each other out. In a playlist the copy keeps its delay, since the
  cues play one after another.
- Ctrl+Z takes a paste back. Show Mode locks Paste and Duplicate (Copy still
  works). In a text field, Ctrl+C and Ctrl+V copy and paste text as usual.

## New in 0.18.2: the remote on your phone, like an app

- **QR code:** with the web remote on (File ▸ Settings ▸ Web remote),
  **Show ▸ Web Remote and Stage Display** shows a QR code. Point a phone's
  camera at it and the remote opens: no address to type. When a PIN is set,
  the code has it in it, so the phone doesn't ask.
- **An icon on the home screen:** on the phone, **Share ▸ Add to Home
  Screen** (iPhone, Safari) or **⋮ ▸ Add to Home screen** (Android, Chrome)
  puts an "OCP Remote" icon there. On an iPhone it opens full screen, with no
  browser bars, like an app. On Android it opens in Chrome (a full-screen app
  needs a secure https address, and the remote is plain http on the show's
  network).
- **The Cart on the phone:** cues with **In cart** ticked get big buttons
  under STOP on the remote, with their color and the time left. A tap plays the
  cue (the GO marker stays put), a tap on a playing button stops it, as in the
  Cart window. The phone can only play cues that are in the Cart.
- The phone's screen still goes to sleep on its own: during a show, set its
  Auto-Lock (iPhone) or Screen timeout (Android) longer.
- New: the small `segno` package makes the QR code. The Mac and Windows apps
  include it; with the Linux zip, `./run.sh` installs it the first time it
  starts.

## New in 0.18.1: line up a group's cues right in the cue panel

- Select a group: the timeline in the cue panel now shows **every cue of the
  group at once, each with its waveform**, in lanes that grow to fill the room
  there is. Drag the line between the cue list and the cue panel up to give it
  more (it's remembered).
- **Zoom** with **− / + / Fit** in the group's row, or **Ctrl+wheel** over the
  timeline (around the mouse), up to 3,200 %.
- Everything the Timeline window does works there too: drag a cue to slide
  it (it snaps; **Shift** = fine steps, no snapping), drag past GO to cut its
  start, drag its left or right edge to trim it, **← / →** to nudge the selected
  cue by 10 ms (Shift: 1 ms). The Timeline window stays, for a second screen.

## New in 0.18: UNDO, and NOW PLAYING lanes

- **UNDO** (the button next to PAUSE, or **Backspace**): for 5 seconds after
  a GO, Fade & GO or STOP, take it back. Pressed GO too early, or Esc by
  accident? UNDO:
  - stops what the mistake started (a short fade),
  - brings back what it stopped, **from the exact spot where it stopped**,
    fading back in (a cue that was paused stays paused),
  - takes back a Fade cue or Devamp that GO ran, lets a cue that was waiting
    out its delay wait out the rest, starts a video again where it went dark,
  - puts the GO marker back where it was.

  The button lights up with its countdown; after 5 seconds (or the next GO or
  STOP) it goes grey and the stopped sound is let go. Esc Esc (stop instantly)
  is taken back in one go. What UNDO can't take back: lighting, MIDI and OSC
  cues already sent (it says which, so you can go back on the desk), and a ↓
  auto-follow that fired later on its own.
- **NOW PLAYING lanes**: a VIDEO lane and an AUDIO lane, each playing cue with
  its own Pause, Fade and Stop (see "Using it" below). By zilinskas.
- **Edit | Show switch** at the right of the status bar: the same as
  Show ▸ Show Mode (Ctrl+L). By zilinskas.

## New in 0.17: tools for running a show

Things QLab and Go Button operators reach for, in the same simple style.

- **New cues** (Cue ▸ Add Other Cue):
  - **Memo**: plays nothing. A note in the list ("Standby: curtain out",
    "Act 2"): GO stops on it and the STANDBY box shows its notes.
  - **Wait**: takes its Wait time and does nothing else. Comes with ↓, so the
    next cue starts that many seconds later: a pause in a chain of cues.
  - **Start**: starts another cue the way GO would (its delay, ↓ and ⇊),
    without moving the GO marker there. Start cues that start each other in
    a circle stop after one round.
  - **Devamp**: ends a vamp (see below). Empty cue # = every cue that vamps.
- **Vamp until GO.** An audio cue can loop a section until a Devamp: tick
  **Vamp** in its panel and set *from* and *to*, or right-click the waveform
  ▸ *Vamp from here* / *Vamp back from here* / *Vamp between the markers
  around here*. The loop shows as a band on the waveform. When the playhead
  reaches *to* it jumps back to *from*, to the sample. A Devamp cue (or
  **Devamp now** in the panel, or right-click the playing cue) lets it play on
  to its end, and its ↓ then follows as usual. The list says
  "⟲ Vamping" and NOW PLAYING shows "⟲ vamp" instead of a time left.
- **Fade shape** for each audio cue's fade in and out: Smooth (as before),
  Linear, S-curve, or Equal power for crossfades.
- **Arm / disarm** (right-click a cue, or the **Armed** box on its Triggers
  line). A disarmed cue is struck through and marked ⊘: GO, hotkeys and
  triggers pass over it (its ↓ and ⇊ still carry on), ▶ Play still auditions
  it. Allowed in Show Mode, to leave a cue out for one rehearsal. Check Show
  lists the disarmed cues.
- **Load to time** (Show ▸ Load to Time, **Ctrl+Shift+L**, or right-click a
  cue). For rehearsals: type 1:30 and the next GO on that cue or group starts
  it 1 min 30 s in, everything lined up as if it had been playing. Once only;
  its Status says "loaded at 1:30" until then.
- **Cart** (Show ▸ Cart, **Ctrl+Shift+K**): a pad of big buttons for sound
  effects, a doorbell, walk-on music. Tick **In cart** on a cue's Triggers
  line to give it a button. A click plays it (the GO marker stays where it
  is), a click on a playing button stops it. Buttons show the cue's color,
  its hotkey and the time left. Space, Esc and hotkeys work in the Cart too.
- **Web remote and stage display** (File ▸ Settings ▸ Web remote, off by
  default). Any phone, tablet or computer on the same network, nothing to
  install:
  - `http://<this computer>:8088/`: GO, STOP, PAUSE, Fade & GO, standby
    up / down, what's playing and what's next with its notes. For the stage
    manager or a second operator.
  - `http://<this computer>:8088/stage`: a stage display for a monitor in the
    wings or the booth: a big clock, what's playing and its time left, what's
    next and its notes, and the countdown.
  - A **PIN** can be set; the stage display then takes it in its address
    (`/stage?pin=1234`). Show ▸ Web Remote and Stage Display shows the
    addresses and opens the stage display on this computer.
  - Cues can only be fired from the remote page itself, never from a web
    page of another site open on this computer or on a phone. After 5
    different wrong PINs, a device has to wait 30 seconds.
- **Countdown** (Show ▸ Countdown on the Stage Display): "15 Intermission"
  counts 15 minutes down, big on the stage display and in the window.
- **Export Cue Sheet** (File menu): the cue list as a page to print or save
  as PDF from a browser (.html), or as a spreadsheet (.csv): numbers, names,
  files, lengths, fades, levels, Then, triggers and notes.
- **Safer show control:**
  - **Accept control from** (File ▸ Settings ▸ Show control): only these IP
    addresses or ranges (e.g. `192.168.1.0/24`) can control the show over OSC
    and the web remote. Empty = anyone, as before. This computer is always
    let in.
  - **▶ Play on a group never sends its Network or MIDI cues** to the
    lighting desk or the mixer; their Status says "not sent while
    auditioning". GO still sends them, and ▶ Send now in a Network or MIDI
    cue's own panel still tests one.
  - OSC in also takes `/pause`, `/resume`, `/devamp` and `/cue/N/devamp`.
- **QLab import** brings in Memo, Wait, Start and Devamp cues, and keeps
  disarmed cues disarmed.
- File ▸ Settings scrolls when it's taller than the screen.

## New in 0.16.3: trim a track by its edges

In a group's timeline (the Timeline window, or the group's own panel), drag a
track's **edges**, like a region in an audio editor:

- the **right edge** sets where it ends (its End);
- the **left edge** cuts or brings back its beginning (its Start), while the
  sound stays where it is in time: what's left plays at the same moment.

The edges snap to the other tracks, the green point and GO (Shift = fine
steps, no snapping). Fades stay at the edges, and a track never gets shorter
than its fades. The mouse pointer turns into ↔ over an edge. Locked in Show
Mode; Undo works.

## New in 0.16.2: slide a track to sync it

To line up tracks that play at the same time, without cropping a file or
adding silence to it in another program:

- **In a group's Timeline window** (group the tracks with Ctrl+G, then
  Ctrl+Shift+T): drag a track right and it starts later. Drag it left
  **past GO** and it keeps sliding: its beginning is cut instead (its Start
  trim grows), like a clip sliding off the left edge of an editor. Its fades
  and markers come along, and it still snaps to the other tracks.
- **Fine nudges:** click a track in the timeline, then ← / → move it 10 ms,
  and Shift + ← / → move it 1 ms. Left past GO cuts its start the same way.
- **In the cue panel:** drag the bright part of the waveform (between the
  yellow markers) to slide the whole excerpt along the song: same length,
  same fades.

The files are never changed: only the cue's Delay and Start / End move.

## Fixed in 0.16.1

- **Sound card trouble is no longer silent.**
  - If the audio output stops (unplugged, switched off, or taken by another
    app), a banner says so.
  - If the output chosen in Settings isn't connected, a banner says the
    sound is going to the system default instead.
  - **File ▸ Reconnect Audio Output**: plug the interface in (or back in),
    then use this to find it and reopen the show and audition outputs,
    without restarting the app. It stops whatever is playing.
  - The app now lets go of the sound card properly when it stops or fails to
    start (this mostly affected the Mac), so another app, or the next start,
    can use it.
- **Video sound plays on the chosen output**: the show output for the
  screens, the audition device for the ▶ Play preview. This works on the Mac
  and Windows; on Linux the device names don't always match, and the sound
  may still play on the system default.
- **Less memory over a long session:** opening another show lets go of the
  previous show's decoded audio and video thumbnails.
- **Loading a damaged file can't hang any more** (ffmpeg's messages no
  longer block the decoding).
- **OSC input survives bad packets:** a broken or hostile OSC message used to
  freeze or stop the OSC listener; it is now skipped. The black screen
  picture no longer sits in the shared temp folder.
- Every test now runs on GitHub for each pull request.
- Contributed by zilinskas (pull requests #19 and #20).

## New in 0.16: Pause, and Auto level

- **PAUSE** (the button next to STOP, or the **P** key): everything playing
  fades out quickly and holds its place. The button turns into **RESUME**;
  P again fades it all back in from the same spot.
  - The fade is set in File ▸ Settings ▸ Pause fade (0.5 s by default, 0 for
    an instant cut).
  - Everything waits: audio, video (the picture freezes, its sound fades),
    cues still in their delay, groups, playlists and auto-follow (↓).
  - GO still works while paused: the next cue plays, the paused ones stay
    paused until you resume. Esc stops everything, paused cues included.
  - Works in Show Mode, from a video window, and in Show ▸ Pause.

- **Auto level** (Show ▸ Auto Level): one switch, and every audio cue plays at
  the same loudness. No more riding the fader between a loud modern track and
  a quiet old recording.
  - Each file's loudness is measured once, when it loads (in LUFS, the way
    broadcasters measure it), and the cue is turned up or down to match.
    Nothing is processed during the show: no compressor, no pumping, the
    music keeps its own dynamics.
  - **Show ▸ Auto Level Target**: 0, −3, −6, −9 or −12 dB. 0 dB is −18 LUFS.
  - Never clips: a quiet file is only raised as far as its loudest peak
    allows (up to +12 dB). The cue panel then says "(peaks)": pick a lower
    target so every cue has room, or raise that cue's Level yourself.
  - The cue panel shows what Auto level does to the cue (for example
    "Auto −7.7 dB"); the cue's own Level adds on top. Untick **Auto** on a cue
    to keep it as recorded, for example a sound effect that should stay quiet.
  - Saved with the show; off in older shows until you turn it on. Fade cues
    and group levels work as before. Video cues are not changed.

## New in 0.15.2: an app icon

- **Open Cue Player has its own icon**: a play triangle in a ring, in the
  Multiprods blue-to-red gradient. It shows in the Dock and Finder on the
  Mac, in Explorer and the taskbar on Windows, and on the window and
  taskbar on Linux. The small sizes have thicker lines so they stay clear
  in menus.
- **Linux: a menu entry and a desktop icon.** Run `./run.sh --install-launcher`
  once (see "Install" below) and Open Cue Player appears in the
  applications menu and on the desktop, with its icon.

## Fixed in 0.15.1

- **The waveform's scale is readable again.** With the start of a cue at the
  very beginning of the file, the yellow start handle and the fade-in square
  covered the 1.0 / 0 / −1.0 numbers on the left. The numbers now sit clear
  of the handles, in every look and text size.

## What's new in 0.15: three looks, new waveforms, a clearer top of the window

- **Three looks**, picked in **View ▸ Look**, in File ▸ Settings, or with the
  buttons at the right of the menu bar. The change is instant, even during
  the show, and it's remembered.
  - **Dark**: the usual look, tidied up. A cue that plays is blue, a cue that
    fades out is orange, and the cue on standby is amber: colors that people
    with color blindness can tell apart.
  - **Booth**: nothing bright on the screen, so the operator's eyes stay used
    to the dark. Amber text, dim GO and STOP.
  - **High contrast**: black and white, thick borders, and Atkinson
    Hyperlegible, a font made for people with low vision.
- **Text size**: 100 % to 200 % (View ▸ Text Size, or **Ctrl+=** and
  **Ctrl+-**). Everything grows, not just the cue list.
- **NOW PLAYING and STANDBY**: the top of the window is now two boxes.
  - **NOW PLAYING** (blue): the cue that is sounding, with the time left in
    big numbers and its waveform as the progress bar, then the other cues
    playing.
  - **STANDBY** (amber): the cue GO fires next, its notes, and a line with
    its type, output, length and fades.
  - GO and STOP show their keys (Space, Esc). The tool buttons moved under
    the two boxes.
- **Waveforms like an audio editor** in the cue panel: left and right one
  above the other (one lane for a mono file), the peaks in a darker color
  with the RMS (the loudness you hear) lighter inside, a 1.0 / 0 / −1.0 scale
  on the side.
  - **Zoom**: the − / + / Fit buttons above the waveform, or **Ctrl+wheel** on
    it (around the mouse). Zoomed in, the wheel moves along the file and the
    view follows the playhead. All the way in, it draws the samples
    themselves, to trim on the exact spot.
  - The first time a file is shown after the update, the app makes its new
    picture from the sound it already decoded: nothing is decoded again.
- **States in words, not only colors.** The Status column says
  "▶ Playing", "↘ Fading out", "→ Standby", "○ Ready" or "⚠" and the problem,
  so no one has to rely on telling colors apart. Playing rows are in bold.

## What came in 0.14: markers, the playing strip, the Timeline window

- **Markers on the waveform**
  ([issue #9](https://github.com/JPP-NYC/open-cue-player/issues/9)).
  Pink lines that mark spots in a file: a hit, a cue line, where the lights go.
  - Add one with **M** (or the ◆ Marker button): while the cue plays it goes
    where the red playhead is, so you can tap M on the beat; otherwise it goes
    at the green point. Or right-click the waveform ▸ Add marker here.
  - Drag a marker to move it. Double-click it to type its exact time and give
    it a name. Right-click it to delete it, or to delete all the markers.
  - Click a marker to listen from it (it sets the green point).
  - Markers are saved with the show, undo like any edit, and show on the
    cue's bar in group timelines.
- **The playing strip**
  ([issue #10](https://github.com/JPP-NYC/open-cue-player/issues/10)).
  At the top of the window (in the NOW PLAYING box since 0.15), a waveform of
  the cue that is playing, with its playhead, its markers and the time left. After GO the cue list moves on,
  but the strip stays on the earliest cue still playing. Tick **Pin at top**
  in a cue's panel to keep that cue on the strip until it ends, whatever
  starts after it.
- **Timeline window** (Show ▸ Timeline Window, Ctrl+Shift+T, or the button in
  a group's panel). A group's cues side by side in a big window you can put on
  another screen:
  - each cue is a full clip, with its waveform, its fade-in, hold and
    fade-out, and its markers;
  - every cue starts at its own time after GO, at the left edge of its bar:
    the order of the rows changes nothing;
  - Network and MIDI cues are diamonds where they fire, so light cues can be
    lined up with the music;
  - a dragged cue snaps to the other cues' starts and ends, to their markers
    and to the green point (Shift = fine steps, no snapping);
  - zoom with − / + / Fit or Ctrl+wheel; Space and Esc work in this window too.
  - It follows the cue list: select a group, or a cue in one, and it shows that
    group. Select a cue outside any group and it keeps the last group.
  The small timeline in a group's panel also draws Network and MIDI cues as
  moments now (they used to look like clips that never ended).

## What came in 0.13.2: Fade & GO

- **Shift+Space = Fade & GO.** Everything that's playing fades out while
  the cue at the GO marker starts: a crossfade in one key. The fade takes
  2 s by default (File ▸ Settings ▸ Fade & GO fade), separate from Esc.
  Shift+click on the GO button does the same, and so does Shift with the
  other GO keys (Enter, Page Down). It's in the Show menu too.
- Like Esc, the cues that fade out don't start their ↓ next cue when they
  end, and cues still waiting in their delay are cancelled.

## Fixed in 0.13.1

- **Windows with two or more monitors:** a video cue now plays on the screen
  picked in its screen menu. Before, Windows' own monitor order could send
  it to another monitor
  ([issue #4](https://github.com/JPP-NYC/open-cue-player/issues/4)). The
  self-test now lists the screens too.

## What's new in 0.13: Mac and Windows

- **Ready-made Mac app and Windows program.** Nothing else to install:
  video (libmpv), ffmpeg and MIDI are inside. GitHub builds them for each
  release and checks that they start, play audio files, show video and
  find MIDI.
- **Video on the Mac** is drawn inside the player's own window (macOS
  doesn't let the video engine open a window of its own). Same fades, keep
  black, X to stop, and Space / Esc on the video window, as on Linux.
- **Self-test:** `OpenCuePlayer --self-test` (or `./run.sh --self-test`)
  lists what the player found: audio, video, ffmpeg, MIDI. Add `--video` to
  check that a picture reaches the screen. Handy when something won't play.

## What came in 0.12: show control

- **Hotkeys.** Every cue has a **Triggers** line at the bottom of its panel.
  Click **Hotkey** and press a key (F2–F12, a letter, a number, with Shift or
  Alt if you like). That key fires the cue, wherever the GO marker is, the
  same way GO would (delay, ↓, ⇊). Keys that already do something (Space,
  Enter, Esc, arrows, Delete, F1, Ctrl+…) are refused, and so is a key
  another cue already has. Hotkeys work in Show Mode, but not while you're
  typing in a field.
- **Network cues** (Cue ▸ Add Network Cue, **Ctrl+Shift+N**, or the button
  with three linked dots). They send OSC over the network:
  - **ETC Eos**: fire a cue (cue # and list #), press GO, or fire a macro
  - **Behringer X32 / Midas M32**: recall a scene (00–99)
  - **Behringer Wing**: load an item of the show open on the console
  - **any OSC device**: type the message, e.g. `/eos/chan/1/at 50`
  First list your devices in **Show ▸ Network Devices**: a name, the type,
  the IP address and the port (8000 for Eos is common; 10023 for X32;
  2223 for Wing). **Send test** checks the connection (the X32 and Wing
  answer it). The devices are saved with the show.
  In Eos: Setup ▸ System ▸ Show Control ▸ OSC: turn **OSC RX** on, with the
  same port.
- **MIDI cues** (Cue ▸ Add MIDI Cue, **Ctrl+Shift+M**, or the button with
  the MIDI socket): program change, note, control change, **MSC GO / STOP /
  RESUME** for a lighting desk (device ID, cue #, list #), or raw bytes.
  They go to the **MIDI output** chosen in File ▸ Settings ▸ Show control.
- **Network and MIDI cues work like any cue**: GO them, put a Delay on
  them, chain them with ⇊ / ↓, or put them in a group ("song + lights cue"
  on one GO). **▶ Send now** in the panel tries one without moving GO. The
  list shows what each one sends, and when it last went out.
- **MIDI in** (File ▸ Settings ▸ Show control):
  - **GO from MIDI** / **STOP from MIDI**: click Learn, then press your
    pedal, pad or button.
  - **Per cue**: Learn on a cue's Triggers line: that note / button fires
    the cue.
  - **Follow MSC from the lighting desk**: when the desk sends MSC GO for
    cue 12, cue 12 fires here.
  - Linux: USB MIDI interfaces work as they are, nothing to install.
- **OSC in** (File ▸ Settings ▸ Show control, off by default): listen on a
  port (53000, like QLab) for `/go`, `/stop`, `/panic`, `/cue/12/start`,
  `/cue/12/stop`, `/playhead/12`. Controllers made for QLab (TouchOSC,
  a Stream Deck…) work as they are.
  - **Follow Eos**: when Eos fires cue 12, cue 12 fires here. In Eos, set
    OSC TX on, with this computer's address (Settings shows it) and the port.
- **Check Show** also checks the new cues: a Network cue with no device or
  IP address, a MIDI cue with no MIDI output chosen, a hotkey or MIDI trigger
  used twice.

## What came in 0.11.3

- **License: GPL-3.0.** The full text is in the new `LICENSE` file.
  Nothing else changed in the app.

## What came in 0.11.2

- **Loop × for playlists.** On the playlist's **Plays** line in the cue panel:
  - **Loop ×**: click the ▲ ▼ arrows (or type a number) for how many
    times the whole list plays: *off* = once, ×2 = twice, ×3… up to ×99.
    Then the playlist ends, and a ↓ on it starts the next cue.
  - **Forever**: start again from the top until it's stopped (the ×
    counter is greyed out while Forever is on).
  - The list shows the total length (e.g. `12:30 ×3`), and while it plays,
    which time through it is on: `▶ 2/5 · loop 2/3  Song  1:02  −2:31`.

## What came in 0.11.1

- **Move the red line in a playlist or group.** In the timeline in the cue
  panel, the red line shows where it's playing. Now you can move it:
  - **drag the red line** (or the little red handle on the time ruler) and
    let go: playback jumps there, even into another track. The next
    tracks follow on as usual.
  - **click** the time ruler or any empty spot in the timeline to jump
    straight there.
  - When nothing is playing, a click sets a **green start point**:
    ▶ Play starts the playlist there, and a double-click plays from there.
    GO always starts from the top.
  - In a plain group, every cue jumps to where it would be at that time.
  - It works in Show Mode too (it changes playback, not the show).
  - Tip: to see the timeline while the playlist plays, click its row. That
    also puts the GO marker on it, so click the next cue before you press GO.

## What came in 0.11

- **Playlists.** The **Pl** button in the tool row (or Cue ▸ New Playlist,
  **Ctrl+Shift+P**) makes a playlist: one row in the cue list, one GO, and its
  cues play one after another, with no need to set ↓ on each.
  - Select some cues first and press **Pl**: they become the playlist.
    With nothing to take in, you get an empty playlist and a file picker to
    choose its tracks. You can also drop files (or drag cues) onto it later.
  - Back to back, no gap. For a gap before a track, drag its bar to the right
    in the playlist's timeline (the cue panel).
  - **Loop** (see 0.11.2 above) and **Shuffle** (a new random order each
    time round) are in the cue panel, on the **Plays** line. That line
    also turns any group into a playlist, or a playlist back into a group.
  - While it plays, its row shows the track and the time left, e.g.
    `▶ 2/5  Song  1:02  −2:31`.
  - STOP, Esc or a Stop cue stops it for good; so does stopping any one of
    its tracks.
  - A Fade cue aimed at a playlist also sets the level of the tracks still
    to come, so faded preshow music stays down.
  - ↓ on the playlist starts the next cue when its last track ends (never,
    with Loop on: Check Show warns about that).
  - ▶ Play auditions the whole playlist.
- A `.gitignore` file for GitHub: it keeps show folders, media files and
  QLab workspaces out of the project.

## What came in 0.10.1

- **Go and play / Go and wait** for "Go to cue #" (in the cue panel, right
  after the cue number). It says plainly what happens at the target cue:
  - **↓ + Go and play** — when this cue ends, the target cue plays.
  - **↓ + Go and wait** — when this cue ends by itself, the GO marker goes
    to the target cue and waits for GO. While the cue is playing, GO still
    fires the next cue in the list (a Stop cue right after a song, say). If
    you stop the cue by hand, the marker stays where it is.
  - **●** always means go and wait (the marker jumps there as soon as you
    press GO); **⇊** always means go and play (both start together). Picking
    the other choice switches Then for you, with a message saying what changed.
  - The list shows `→1 wait` in the Then column for a go-and-wait cue.

## What came in 0.10

- **Fade cue** (Cue ▸ Add Fade Cue, Ctrl+Shift+F, or the ramp button in the
  tool row). It changes the level of a cue that is already playing, for
  example walk-in music down under the curtain speech, then another Fade cue
  to bring it back up. In its panel: **Fades cue #**, **Fade to** (the level),
  and **Fade time**. Fade to -60 dB is silent but still playing; use a Stop
  cue to actually stop it. It's added for the nearest cue above it, and its
  name follows the settings ("Fade cue 1 to -20 dB") until you type your own.
- **Audition to headphones.** File ▸ Settings ▸ **Audition (▶ Play)**: pick
  other outputs of your interface (e.g. 3+4 for the booth headphones) or
  another sound device. Then ▶ Play, double-clicking the waveform and Ctrl+P
  play only there, never to the house, while GO always plays to the show
  outputs. Auditioning rows show 🎧 and turn purple. If the audition outputs
  aren't available, the cue is not played at all (it never falls back to the
  house). A video auditions in a small preview window instead of full screen.
- **Show Mode** (Show ▸ Show Mode, **Ctrl+L**, or the padlock): locks editing
  for the performance. GO, STOP, ▶ Play, Go to cue and flags still work;
  adding, deleting, moving, dragging, the cue panel, Undo and Settings are
  locked. An orange **SHOW MODE** label shows it's on, it asks before
  unlocking, and it stays on if the app is restarted.
- **Notes, colors and flags.**
  - **Notes** box at the bottom of the cue panel. The notes of the cue on
    standby show in the STANDBY box, and a ✎ in the list marks cues with notes
    (hover the name to read them).
  - **Color** picker next to the name (or right-click ▸ Color, for several
    cues at once): a color strip at the start of the row.
  - **⚑ Flag** a cue to come back to it later (works in Show Mode too, so you
    can mark something during a run).
- **Check Show** (Show ▸ Check Show, **Ctrl+K**, or the clipboard button).
  Lists what will go wrong before the audience finds out: missing or
  unreadable files, Stop / Fade / Go to cue numbers that don't exist,
  outputs or screens that aren't there, duplicate cue numbers, empty groups,
  trims that leave nothing, fades longer than the cue, and the flagged cues.
  Double-click a line to go to that cue. A **⚠ badge** in the tool row shows
  how many problems there are (hover it for the list); it updates as you work.
- **QLab import** now brings in Fade cues that fade to a level (as Fade
  cues), plus cue notes, colors and flags.

## What came in 0.9

- **Video editing, like audio.** Select a video cue and the panel shows a
  strip of its frames (and its soundtrack underneath, if it has one):
  - drag the **yellow markers** to trim the start and end
  - drag the **white squares** for the fade in / fade out (to and from black)
  - **click** the strip to set the green point: the picture on the right
    shows that exact frame; ▶ Play starts there; double-click plays from there
  - click while the video plays to jump there
  - GO always plays from the start marker, with its fade-in
  The frames are read once in the background (needs ffmpeg) and remembered.
  Still images show in the preview; they stay up until stopped.

## What came in 0.8

- **Undo / Redo**: Edit menu, **Ctrl+Z** / **Ctrl+Shift+Z** (or Ctrl+Y), and
  the two curved arrows at the start of the tool row. It says what it will
  undo, e.g. "Undo edit cue 3 (fade in)", and covers every change to the show:
  edits, add, delete, move, group, Then, Go to cue, Stop cues. Dragging a
  waveform marker counts as one step. While typing in a field, Ctrl+Z undoes
  the typing first. The history starts fresh when you open, import or start
  a show. Playing cues keep playing when you undo.
- **Fixed: video window wouldn't close.** Clicking the X on a video window
  did nothing and left a frozen window that STOP couldn't reach. Now the X
  stops that video and closes its window, and STOP also closes any video
  window left open with nothing playing.

## What came in 0.7.1

- **Tool row under GO / STOP**: small buttons for the everyday cue work —
  add files, add a Stop cue, move up / down, group / ungroup, go to cue,
  play the selected cue, black screen, settings. Hover a button to see what
  it does and its keyboard shortcut. (No Delete button, on purpose: deleting
  stays in the Cue menu and the Delete key, with a confirmation.)

## What's new in 0.7

- **Stop cue** (Cue ▸ Add Stop Cue, Ctrl+T): when GO reaches it, it fades out
  and stops what's playing. In its panel:
  - **Fade out**: how long the fade takes (0 = stop instantly)
  - **Stops cue #**: empty = everything playing; a cue number = just that cue
  - It only stops what was already playing, so a Stop cue with ⇊ into the
    next cue gives you "fade everything out and start the next one".
  - ↓ after a Stop cue starts the next cue once the fade is done.
- **Import QLab workspaces** (File ▸ Import QLab Workspace…): opens .qlab4,
  .qlab5 and .qlab5backup files. Brings in audio and video cues (trims,
  level, pre-wait as Delay, auto-continue ⇊ / auto-follow ↓, loops), groups,
  Stop cues, and Fade cues that fade to silence (as Stop cues with that fade).
  Other cue types are listed in the import report.
  - The workspace doesn't contain the sound files. Put the show's media folder
    next to the workspace, or point the importer at the folder when it asks.
  - Then File ▸ Save As to make a show folder with copies of the media.
- **Find Missing Media** (File menu): point at a folder and every missing file
  is looked up there by name.
- The launcher repairs a half-made Python environment by itself.

## What came in 0.6

- **Go to cue #, per cue** (in the cue panel, next to Then): where the show
  goes after this cue. Leave it empty for the next cue in the list, or type a
  cue number:
  - with **●** the GO marker jumps to that cue after GO, and waits for GO
  - with **↓** that cue plays when this one ends ("play directly")
  - with **⇊** that cue plays at the same time as this one
  - type the cue's **own number** with ↓ to **loop** it until you stop it
  The list shows the target after the Then icon (for example `↓ →12`).
  If the number doesn't exist, the show simply continues with the next cue.
- **Quick jump moved to a pop-up:** Ctrl+J (Show ▸ Go to Cue…). Type a number,
  Enter = stand by on it, Shift+Enter = play it now, Esc closes the box.

## What came in 0.5

- **Faster start:** the launcher no longer reinstalls the Python parts after
  every update (only when they actually change), and no longer probes the
  sound and video libraries on every launch. The window opens first, then the
  sound card connects. The terminal shows a line like
  `ready in 0.8 s (… audio 0.3 s)`; Help ▸ About shows it too.

## What came in 0.4

- **Then** — the icon after each cue's name says what happens next.
  Click it to change:
  - **●** just this cue (the default)
  - **↓** when this cue ends, start the next cue automatically. Set an
    **after** time in the cue panel for blank space between them.
    The handover is timed to the sample, so music can segue without a gap.
  - **⇊** start the next cue at the same time as this one
  - Chains work: ↓ and ⇊ on several cues in a row run them all.
    The GO marker skips cues that started on their own.
  - Esc cancels a ↓ that hasn't happened yet. ▶ Play (auditioning) never
    triggers ↓ or ⇊; only GO does.
- **GO key** in File ▸ Settings: Space (default), Enter, or Page Down
  (what most presentation clickers send). Esc always stops everything.

## What came in 0.3

- **Group cues:** select some cues (Ctrl+click or Shift+click) and press
  **Ctrl+G**. One GO starts every cue in the group. Each cue inside stays
  fully editable (level, output, trims, fades, listening point).
  - The group's panel shows a **timeline**: drag a cue right to start it
    later (blank space before it). Click a cue in the timeline to edit it.
  - **Group level** raises or lowers all its cues together.
  - Drag cues or files onto a group in the list to add them.
    Ctrl+Shift+G (or right-click ▸ Ungroup) takes them back out.
- **Delay** on every cue: blank time between GO and the cue starting.
- **Stand by after a cue ends:** when the cue at the GO marker finishes by
  itself, the marker moves to the next cue, ready to go. Cues you stop by hand
  leave the marker where it is. (Switch in File ▸ Settings.)

## What came in 0.2

- **Listening point:** click the waveform to set where ▶ Play starts.
  Clicking while the cue plays jumps there. Double-click plays from that spot.
- **Video window closes** when a video stops or ends. To hold a black screen
  instead (with a projector), turn it on in File ▸ Settings, or use
  Show ▸ Black Screen (Ctrl+B).
- **Outputs and screens per cue:** each audio cue picks its output, each video
  cue picks its screen, with a "Use for all…" button for the whole show.

## Install on a Mac

Needs macOS 15 (Sequoia) or newer, on an Apple silicon Mac (M1 or later).

1. Download `OpenCuePlayer-…-mac.zip` from the
   [Releases page](https://github.com/JPP-NYC/open-cue-player/releases/latest)
   and double-click it. Drag **OpenCuePlayer** into your Applications folder.
2. Double-click it. The first time, macOS says it can't check the app for
   malicious software, because the app isn't signed with an Apple account yet.
   Click **Done**, then open **System Settings ▸ Privacy & Security**, scroll
   down and click **Open Anyway** next to "OpenCuePlayer was blocked".
   Confirm with your password. After that it opens normally.
3. If macOS says the app "is damaged", open Terminal and run
   `xattr -dr com.apple.quarantine /Applications/OpenCuePlayer.app`,
   then open it again.

If you use show control (OSC to or from a console), macOS asks once whether
Open Cue Player may connect to devices on your local network: click
**Allow**. (Changed your mind? System Settings ▸ Privacy & Security ▸
Local Network.)

## Install on Windows

Windows 10 or 11, 64-bit.

1. Download `OpenCuePlayer-…-windows.zip` from the
   [Releases page](https://github.com/JPP-NYC/open-cue-player/releases/latest),
   right-click it and choose **Extract All**. Keep the whole
   `OpenCuePlayer` folder together.
2. Double-click `OpenCuePlayer.exe`. The first time, Windows may say
   "Windows protected your PC": click **More info**, then **Run anyway**.
   The app isn't signed yet; that's all the warning means.

Windows may ask about network access the first time: allow it on private
networks if you use OSC.

## Install (Ubuntu / Ubuntu Studio)

1. Install the system pieces (one time):

   ```
   sudo apt install python3-venv libportaudio2 libmpv2 libxcb-cursor0 ffmpeg
   ```

   `libmpv2` is for video, `ffmpeg` lets it read M4A/AAC audio.
   If `libmpv2` isn't found, run `apt search libmpv` and install the library it lists.

2. Unzip the folder anywhere, open a terminal in it, and run:

   ```
   ./run.sh
   ```

   (If it says "permission denied", use `bash run.sh`.)
   The first run downloads the Python parts (about 150 MB, one time).
   After that it starts in a couple of seconds.

   Updating: unzip the new version over the old folder, or into a
   new folder. Your shows and settings are kept.

3. Optional: put Open Cue Player in the applications menu and on the desktop,
   with its icon:

   ```
   ./run.sh --install-launcher
   ```

   Run it again if you move the folder. (On Ubuntu's desktop, if the icon
   shows as a text file, right-click it and choose "Allow Launching".)

## Using it

- **Add cues:** drag audio or video files (or a whole folder) into the cue list.
- **GO:** press **Space**. The cue marked ▶ plays and the marker moves down.
  Click any cue (or use the arrow keys) to choose what plays next.
- **Fade & GO:** **Shift+Space** (or the **FADE & GO** button next to GO)
  fades out everything playing (2 s by default) while the cue marked ▶ starts.
- **Fade out other audio:** each audio cue has a **Fade out other audio** box
  and time on its Fade shape line. When the cue starts (after its delay), any
  other audio already playing fades out over that time (3 s by default) and
  stops, so one song takes over from the last without a Stop cue. Untick it
  on sound effects that play over the music. Cues started with it (its group,
  ⇊) keep playing, and video isn't touched. New audio cues start with it
  ticked; cues in shows saved before this option start with it off.
- **Stop:** **Esc** fades everything out (1 s by default).
  **Esc twice** stops instantly.
- **Pause:** **P** (or PAUSE) fades out and holds everything; **P** again
  resumes from the same spot.
- **UNDO:** **Backspace** (or UNDO) for 5 seconds after a GO, Fade & GO or
  STOP takes it back: what it started stops, what it stopped carries on from
  where it stopped, and the GO marker goes back. Network / MIDI cues already
  sent can't be unsent.
- **NOW PLAYING** splits what is playing into a **VIDEO** lane (one row per
  screen) and an **AUDIO** lane (one row per cue, oldest first). The big
  waveform strip leads the lane of its cue. Each row has its own buttons:
  **Pause** (it holds its place; ▶ carries on), **↘ Fade** (fades it out over
  the Fade & GO time) and **■ Stop** (the Stop fade; Alt+click stops at once).
  A cue paused on its own stays paused when the big PAUSE / RESUME is used.
  More than three cues in a lane fold into "+ N more" (hover it for the list).
  Click a row to select its cue in the list.
- **VIDEO OUT** (Mac only for now): the box at the bottom right shows a small
  copy of the picture the app is drawing on the video screen, fades and black
  included. Its drop-down sets how often it is copied: **Off**, every 10, 5, 2
  or 1 s (2 s to start with), or **Live** (about 10 a second). Nothing is copied
  in between, nor when it's off or hidden (View ▸ Video Output Preview); a new
  cue gets one copy right away. With video on several screens, click the picture
  for the next one. It can't see the projector itself (switched off, wrong
  input, bad cable after the computer).
- **Groups in the list:** a group's rows are shaded, its cues are indented, and a
  bracket beside them ends at a line under the last one. The bracket stays in
  view while the rows are playing, fading or next up. Give the group a color to
  color its bracket.
- **Edit a cue:** select it and use the panel at the bottom.
  - Drag the **yellow markers** on the waveform to set start and end.
    **Ctrl+wheel** (or − / + / Fit) zooms in to trim precisely.
  - Drag the **white squares** to set the fade-in and fade-out.
  - **Double-click the white line** (audio) to add a **volume point**, then drag
    it up or down to bring that part down or back up. Right-click ▸ **Add a
    volume region here** gives four points; drag the line between the middle two
    to set the region's volume (see "New in 0.18.8").
  - **Click** the waveform to set the green **listening point**, then ▶ Play
    to hear your edit from there. Double-click plays straight away.
  - **M** adds a pink **marker** (at the playhead while it plays, otherwise at
    the green point). Drag it to move it, double-click it to name it,
    right-click to delete it.
  - Or type exact values in the boxes. Your original files are never changed.
- **Same loudness for every cue:** Show ▸ Auto Level (see "New in 0.16").
- **Try a cue without moving the GO marker:** ▶ Play (Ctrl+P). Set an
  audition output in Settings to hear it on headphones only.
- **Groups:** Show ▸ Timeline Window (Ctrl+Shift+T) shows a group's cues
  side by side, big. Drag a cue to change when it starts after GO; drag it
  past GO to cut its start and line it up with the others (← / → nudge it);
  drag its edges to trim it.
- **Before the show:** Show ▸ Check Show (Ctrl+K), then Show Mode (Ctrl+L).
- **Output / Screen:** the picker in the cue panel. "Use for all audio cues"
  (or "all video cues") applies it to every cue of that kind, and to new ones.
- **Video:** plays full screen on its screen, with fades to and from black.
  Space and Esc also work while a video window has focus.

Press **F1** in the app for all keyboard shortcuts.

## Saving

- **File ▸ Save As** creates a show folder:

  ```
  My Show/
      My Show.ocshow    the cue list
      media/            copies of every file the show uses
  ```

  Copy that folder to a USB stick or another computer and it opens intact.
- After the first save, every change is **saved automatically**.
  The previous version is kept as `My Show.ocshow.bak`.
- An unsaved show is autosaved too, and offered back after a crash.
- The last show reopens automatically when you start the app.

## Settings worth knowing (File ▸ Settings)

- **Audio output:** "System default" goes through PulseAudio/PipeWire.
  Pick your interface directly for the lowest delay.
- **Outputs to use:** how many outputs of your interface the cues can pick
  from. Keep 2 with "System default".
- **Buffer size:** 512 is a good start. If you hear crackles, use 1024.
- **Fade & GO fade:** how long Shift+Space takes to fade out what's
  playing (2 s).
- **New audio cues fade out other audio:** whether new audio cues start with
  **Fade out other audio** ticked (on), and its fade time (3 s). Cues already
  in a show keep their own setting.
- **Pause fade:** how long P takes to fade out what's playing before it holds,
  and to bring it back (0.5 s).
- **Double-GO protection:** a second Space within 0.3 s is ignored.
- **Keep a black screen up between video cues:** off by default (the video
  window closes). Turn it on when a projector is in the room.
- **Show video in a window:** for testing on one monitor. It's on by itself
  with a single monitor and off as soon as a second screen is connected,
  until you change it. In a window, the Screen picked for each cue isn't used.
- **Look and Text size:** Dark, Booth, High contrast or a color theme, and
  100 % to 200 %.
  Also in the View menu, which works in Show Mode too.

## Checking for a newer version

**Help ▸ Check for Updates** (on a Mac: in the Open Cue Player menu) looks up
the newest release on GitHub, compares it with yours and says how to get it.
It only looks when you ask, and never installs anything. In Show Mode, or
while cues play, the answer is a line at the bottom of the window, so no
window takes the GO key.

## Limits of this prototype

- One video at a time per screen; no projection mapping.
- Groups can't contain other groups, or Stop, Fade, Memo, Wait, Start and
  Devamp cues.
- Vamp is for audio cues only (not video).
- QLab import: MIDI, OSC, light, network and script cues aren't imported
  yet, nor fades of video size or opacity.
- The web remote is plain HTTP on the local network: use the PIN and the
  "Accept control from" list, and keep it on the show's own network. The QR
  code shows the PIN to anyone who can see the screen, and an address with
  the PIN in it can be passed on. Because it isn't https, Android opens the
  home-screen icon in Chrome rather than full screen, and the page can't keep
  the phone awake.
- Mac and Windows: new in 0.13 and not yet tried in a real show. The Mac
  version needs macOS 15 and an Apple silicon Mac. Running from the source
  code on Mac or Windows works but needs Python, libmpv and ffmpeg installed
  by hand; the downloads are easier.
- Coming next: multiple cue lists.

## Reporting problems

Tell me what you did, what you expected, and what happened.
If the app printed errors in the terminal, paste them too.
Also useful: Help ▸ About shows the audio device and versions, and the
self-test lists what the player found:

- Linux: `./run.sh --self-test`
- Mac: in Terminal,
  `/Applications/OpenCuePlayer.app/Contents/MacOS/OpenCuePlayer --self-test`.
  The app's messages are in `~/Library/Logs/OpenCuePlayer/OpenCuePlayer.log`.
- Windows: in the OpenCuePlayer folder, `OpenCuePlayer.exe --self-test=report.txt`,
  then send `report.txt`. The app's messages are in
  `%LOCALAPPDATA%\OpenCuePlayer\OpenCuePlayer.log`.

## Running the tests

```
.venv/bin/python -m tests.test_core
```

The window tests need a display (or `xvfb-run -a`): `tests.test_ui`,
`tests.test_show_tools`, `tests.test_playlist`, `tests.test_show_control`,
`tests.test_video_editor`, `tests.test_markers_timeline`, `tests.test_looks`,
`tests.test_auto_level`, `tests.test_pause`, `tests.test_slide`, `tests.test_theater`,
`tests.test_group_look`, `tests.test_copy_paste`, `tests.test_rows`, `tests.test_lane_edit`, `tests.test_volume_points`,
`tests.test_menus`, `tests.test_updates`, `tests.test_undo_go [a video file]`,
`tests.test_video_preview <a bright video file>`, and `tests.test_video <a bright video file>`.
`OPENCUE_VIDEO=embedded` runs them with the Mac way of showing video.

GitHub runs all of them on Linux for every pull request and every change to
main (`.github/workflows/tests.yml`). The menu and update tests also run on
Windows and a Mac.

The Mac and Windows builds are made by `.github/workflows/build.yml`
with the scripts in `packaging/`.

## License

GPL-3.0 (GNU General Public License, version 3). Anyone may use, study,
change and share Open Cue Player for free. Anyone who hands out a changed
version must share its source code under the same license. The full text is
in the `LICENSE` file.

The High contrast look uses the Atkinson Hyperlegible fonts (Braille
Institute of America), which come with the app under the SIL Open Font
License 1.1: see `opencue/fonts/OFL.txt`.

The color themes come from [ccthemes](https://github.com/livlign/ccthemes) and
[PoshPalette](https://github.com/livlign/posh-palette), MIT License: see
`opencue/palettes.py`.

## Trademarks

QLab is a trademark of Figure 53. Open Cue Player is an independent
project, not affiliated with Figure 53.

## Credits

Built with AI assistance. Idea, design, features and testing by JP Perreaux.
