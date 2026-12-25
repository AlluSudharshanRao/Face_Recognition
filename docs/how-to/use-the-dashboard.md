# Use the dashboard

The Face Recognition Console is a web page for running the system without writing commands. You can:

- see today's visits at a glance;
- look back through everything the cameras saw, with photos;
- review unknown visitors and add them as known people;
- correct a wrong identification;
- watch the computer's camera with a name over every face;
- check a photo or a video;
- add and remove people, and put them in groups: Blocked, VIP, Staff, or groups you name yourself, some of them hidden;
- get a pop-up and a sound when somebody important arrives;
- change alert rules, matching strictness and how long photos are kept;
- record each person's consent, and delete unknown visitors after a set time;
- find where somebody was seen, from a photo of them;
- add many people at once from a ZIP file;
- give each person who uses it an account with a role, and see who looked at or changed what.

Open the API's address in a browser: it leads to `/dashboard`. Locally that is `http://localhost:8000`, in the [production installation](run-in-production.md) `https://localhost:8443`.

## Finding your way

The pages are listed on the left, in five groups:

- **Watch:** Overview, Live view and Alerts;
- **Review:** Activity and Unknown visitors;
- **Find and check:** Search by photo (which opens Activity's *Find by photo*), Check a photo and Check a video (operators and administrators);
- **People:** People and Groups;
- **Admin:** Settings, and for administrators Accounts and the Access record.

Each page starts with its title, a line on what it is for, and its main buttons on the right. Longer explanations are folded under *How this works*. On a phone or a narrow window the list of pages opens from the menu button at the top left.

Colours mean the same everywhere: green a known person, red an unknown person or Blocked, amber VIP and warnings, teal Staff, violet the groups you add. Gold marks where you are and the main button of a page.

**Light or dark:** the round button at the top right switches between *Match computer*, *Light* and *Dark*; *Your account* has the same choice. It is kept on that computer and browser.

## Sign in

Sign in with your user name and password. The first time, you sign in with a first password from your administrator and then choose your own: at least 10 characters. After 30 minutes without using the dashboard, or 12 hours at most, you are signed out. Ten wrong passwords in a few minutes [lock the address out](../configuration.md#request-limits) for a while.

*Your name* at the top shows your role, and lets you change your password. A forgotten password is reset by an administrator.

### Roles

| Role | Can |
| ---- | --- |
| **Viewer** | Look at the overview, activity, unknown visitors, people, alerts and settings, and use the live view |
| **Operator** | Also add people and photos, put people in groups, record consent, check photos and videos, review visits and correct names, record the live view to Activity, search by photo, add people from a ZIP and download activity |
| **Administrator** | Also remove people, change settings, manage accounts and read the access record |

What a role cannot do is not shown, and the server refuses it.

### The first account

Nobody has an account at first. Either:

- sign in with **the access key** instead (*Sign in with the access key instead*: `ADMIN_API_TOKEN` in `.env`), open **Accounts** and add one for each person; or
- on the server, run `python -m fr_ingest.accounts add-admin <user name>` (in the [production installation](run-in-production.md#accounts-for-the-dashboard): `docker compose exec api python -m fr_ingest.accounts add-admin <user name>`). It asks for a first password.

The access key works as an administrator called "access key". Keep it for setting up and for programs: with accounts, the access record shows who did what. The page keeps the key until you close the tab.

The line at the top shows the system status:

- **All systems running**;
- **Recognition paused: photos are waiting** when no worker runs: photos are kept, and recognised once it runs again;
- **Attention needed:** with the parts that do not work.

Point at it to see each part.

## Overview

The first page shows today:

- **Visits**, and how many of them had known people only;
- **Known people seen**, each person counted once however often they came;
- **With unknown people**: visits with unknown people, and how many unknown people were in them. The tile turns red when there are any;
- **People registered**: everybody added, and how long camera photos are kept.

**Visits by hour** shows each hour of today as a bar: green for visits with known people only, red and striped for visits with unknown people. Each visit counts once, in the hour of its last photo. Point at a bar for the numbers, or press *Show as a table*.

Visits of nobody but people in hidden groups are not counted, and neither are those people.

**Latest visits** shows the last eight visits with their photos. Click one to open it. The page updates itself every 15 seconds.

"Today" is the day of the computer the page is open on.

## Activity

Every visit, newest first by the camera's time, under a heading for each day (*Today*, *Yesterday*, then the date), with the time of day first on each line. There is one line per visit, not per photo: somebody is reported once several photos agree, and not again for a few minutes. Visits from the dashboard say where they came from: *photo check*, *video check*, or the camera *Live view*.

Narrow the list down with:

- **Person:** one box to type a name in or pick from. Click in it to see the registered people, the most recently seen first, each with their photo, groups, number of visits and when they were last seen; type a few letters to narrow the list. Arrow keys and Enter choose; *Anybody*, the box's *×* or *Esc* leave it. Once a person is chosen, a card at the top shows their photo, groups, visits in all, when they were first and last seen and the cameras that saw them most, with *Open in People*; their visits follow, like a call log;
- **Who:** everyone, known people only, or visits with unknown people;
- **Group:** the visits of somebody now in that group, hidden groups included;
- **Camera:** one camera;
- **Source:** everything, cameras only, photo checks, video checks or the live view;
- **Animals and things:** visits with any animal or thing, a whole category such as *All animals*, or one kind, such as *Dog*: only kinds seen so far are listed, with how many visits each (see [Things and animals](things-and-animals.md));
- **When:** *Any time*, *Today*, *Yesterday*, *Last 7 days* or *Last 30 days*, or a range of days in **From** and **Until**;
- **Show hidden groups:** shown when a group is hidden. Visits of nobody but people in hidden groups are left out unless this is ticked. Visits with somebody else, or with an unknown person, are always shown.

The filters in use are shown under them as chips: click a chip's *×* to take that filter away, or *Clear all* for every one. *Show more* loads the next 50.

**Find by photo** (operators and administrators) looks for a face: see [Search by photo](#search-by-photo).

**Download as a spreadsheet** saves what the filters show as a CSV file, at most 10,000 visits. Excel and Google Sheets open it with names in any language. A name that starts with `=`, `+`, `-` or `@` gets a `'` in front, so that a spreadsheet does not run it as a formula.

### One visit

Click a visit to open it. It shows when and where, who was identified with their match and group, and the photo: the last one of the visit.

For each person identified, the face from the camera is shown next to their **registered photo**, so that you can check the match at a glance. The registered photo is the face from the first photo they were added with (see [People](#people)).

The boxes on the photo are worked out again when you open it, against the people known now:

- **green** with the name and the match: a known person;
- **red**: somebody unknown. Click the box to add them (see below);
- **grey and dashed**: a face too small, blurred or turned away;
- **light blue and dashed**, with the name and how sure the model is (*dog 87%*): an animal or a thing.

So a person added after the visit already gets a green box, although the visit itself still says unknown.

Photos are deleted after `FRAME_RETENTION_DAYS` (30 by default), and when a person is removed with their photos. The visit stays in the list, with *Photo deleted*.

**Not this person:** when somebody was identified wrongly, press *Not …* next to their name. The visit no longer counts for them: not in their visits, not in *Known people seen today*, and not when you filter by them. It is marked *Corrected* and counts as a visit with somebody unknown. *Undo* takes it back. The face data of the person is not changed; if this happens often, add a better photo of them, or of the person they were taken for.

*All activity of …* shows every visit of that person.

### When each person was seen

A visit with several photos, such as a video or somebody standing at the door for a while, also shows **when each person was seen** in it, the first seen first:

- a bar from the first photo of the visit to the last, coloured where they are in it: green for a known person, red for somebody unknown, light blue for an animal or a thing (each kind has its own line);
- the times, such as `0:03.5–0:09.0`, counted from the visit's first photo, and in how many of its photos they were;
- their face at each time (the first eight).

Click a bar, a time or a face to see that photo, with a box on them, its number in the visit and the camera's clock time. A name corrected with *Not …* is shown as *Not* that name. Visits recorded before this was added, and single photos, have no times.

## Alerts

When somebody arrives that the alert rules ask for, a **pop-up** appears in the corner of every open dashboard page, whatever page you are on:

- what kind of visitor it is (*Blocked person*, *VIP*, …), or for an animal or a thing its category (*Animals*), the camera and the time;
- the camera photo next to the registered photo;
- *Open* shows the visit; *Dismiss* closes it.

A pop-up for a blocked person stays until somebody dismisses it; the others disappear after a minute. At most four are shown at once.

**Sound:** a pop-up can come with a sound: two short tones, or four urgent ones for a blocked person. *Sound on* at the top switches it off for this browser. Browsers only play sound after somebody clicked on the page once; until then the pop-up says *No sound*.

**Alerts** at the top shows how many came since you last looked, and opens the list of today's alerts.

Good to know:

- The page asks for new alerts every 4 seconds. A browser that hides the tab, or a computer that sleeps, asks less often or not at all: keep the dashboard visible on the screen that is watched.
- An alert shows the group the person was in when it came; changing their group later does not change it.
- Which visits get a pop-up, a sound or are sent is set in [Settings](#settings).

## Unknown visitors

The visits with somebody unknown, newest first: the list to work through.

For each, open it and either:

- click the red box to **add that person**. They are identified from then on, and the visit is named too: it shows them, is in their history on Activity, and leaves this list once nobody in it is unknown. Their other visits as an unknown visitor are then offered to you, to name in one go (see below);
- or press **Mark as reviewed** when there is nothing to do. The visit leaves this list, but stays in Activity.

Tick *Show reviewed* to see the reviewed ones too; *Mark as not reviewed* puts one back.

## Adding a person from a photo

Clicking a red box, on a visit or in the live view, opens a window with that face:

- **New person:** type the name and press *Save*;
- **Another photo of a known person:** to add the face to somebody who is not identified well.

On a visit, the person's name is also put on that visit, as if the cameras had known them then (*named by you* in the visit's window). Below, the window lists the **other visits with an unknown visitor whose face matches** theirs, each with its match:

- those with a match of at least the [match needed to name somebody](#settings) are ticked; the others say *possibly* and are not;
- untick any that are not them, or tick a *possibly* that is, and press *Add … to … visits*. *Not now* leaves them as they are.

Only faces that are still unknown are named: a face already named stays as it is. *Not …* on a named person undoes a name put on by mistake. Visits recorded before faces were kept for search by photo cannot be offered.

The same rules apply as for any reference photo: the face must be large, sharp and looking at the camera. Otherwise the window says what to change, for example *the face is turned away; look at the camera*. A face that belongs to somebody known already is refused; tick *A different person* to add a second person who looks alike.

## Live view

Press **Start the camera** and allow the browser to use it. Several times a second the page sends what the camera sees and draws a box around every face, in the same colours as above.

Above the picture is the response time and how many updates come a second. The list below it has the same faces, with a button for each. Click a red box to add that person, or a green one to add another photo of them. They get a green box straight away.

Good to know:

- Nothing from the live view is saved, put in Activity or sent as an alert, unless *Record to Activity* is on (see below). Only a face you add is kept, as a reference photo.
- People in hidden groups get no box, and are not listed.
- Recognition runs in the API, not in the worker, so it is quicker than *Check a photo*: about 0.1 to 0.5 seconds on a laptop, longer with many faces.
- The boxes come from a picture taken a moment earlier, so they trail a little behind somebody who moves fast. Boxes older than 1.5 seconds disappear.
- The cameras come first. All browsers with the live view open share 3 pictures a second (`LIVE_VIEW_PICTURES_PER_SECOND`): one browser gets about 3 updates a second, five get one every second or two each. While the cameras' photos are more than 2 seconds late, the live view says *Paused while the cameras catch up* and goes on by itself when they are on time.
- The camera stops when you go to another page of the dashboard, sign out or close it. If the computer has several cameras, choose one in the list next to *Stop*.
- Browsers only allow the camera on `https://` addresses and on this computer (`localhost`, `127.0.0.1`).

### Record to Activity

Tick **Record to Activity** to use this computer's camera like a real one. While the camera runs, *Recording* shows how many pictures were sent, and:

- one picture a second is sent the way a camera sends its photos, as camera **Live view**. Pictures with no face, animal or thing in them are not sent;
- the worker recognises them, so visits appear in Activity, in *Unknown visitors* and on the Overview, and alerts are sent;
- a person is reported once several pictures agree, and not again for a few minutes, as with any camera. Sitting in front of the camera for an hour therefore gives a few visits, not thousands;
- the pictures are stored and deleted after `FRAME_RETENTION_DAYS`, like every camera photo.

The live boxes go on as before; recording does not slow them down. Untick it, or stop the camera, to stop recording. It is off each time the page is opened.

## Check a photo

Choose a photo, drop it on the page, or take one with the computer's camera. The page shows:

- the boxes around the faces;
- the response time, split into upload and processing;
- the full answer, under *Technical details*.

**Save to Activity**, ticked to begin with, decides what happens to the photo:

- **ticked:** it goes the same way as one from a camera: stored, queued and recognised by the worker, so the time is the real one, including waiting in the queue. It becomes a visit of one photo in Activity, as camera "Dashboard" (a *photo check*), can be found by [Search by photo](#search-by-photo), and raises alerts like a camera's photo would. It is deleted after `FRAME_RETENTION_DAYS` like every other photo;
- **not ticked:** it is only recognised, at once, as on the live view: nothing is stored, nothing is added to Activity and nobody is notified. Use this to try a photo out.

The page turns the photo into a JPEG of at most 2560 pixels on its longest side before sending it, so that photos from phones are upright and the boxes fit. A camera sends its photos unchanged.

**The match** is shown as a percentage. A face counts as somebody's when the match reaches `MATCH_MIN_SIMILARITY`, where a setting of 0.45 means 45%; the page says which value is set.

## Check a video

Choose a short clip. Frames are taken from it at regular intervals (`VIDEO_SAMPLE_FPS`) and checked as one visit. A bar shows how many are done. The answer lists who was seen and how many unknown people, and the time from pressing send to the answer.

For each person, known or unknown, it shows when they are on screen:

- **a bar** as long as the clip, coloured where they are in it: green for a known person, red for somebody unknown;
- **the times**, such as `0:03.5–0:09.0`: one for each stretch on screen. Somebody who leaves and comes back has several;
- **their face** at each of those times (the first eight), with the time under it;
- the best match, how many frames they are in, and the first and last time they were seen.

Click a bar, a time or a face to see that **frame**, with a box on everybody in it, and to move the video there. Under the frame is its time, its number and the match.

### Look for particular people

To find out whether, and when, particular people are in a video, add photos of them under **Look for these people**, before or after choosing the video:

- a name for each person (or leave it empty: *Person 1*, *Person 2*, …) and one or more photos of them, with *Add photos*. *Add another person* adds the next one; at most 20 photos in all;
- once the video is checked, everybody seen in it is compared with the photos. With several photos of one person, the one most alike counts.

**Your photos**, above the people of the video, then says for each person whether they were found, as whom (*Unknown person 2*, or the name of a known person), how alike, and when they are on screen: click a time to see that frame. Their row below is marked *Matches your photos of …*. *Possibly …* means a little less alike than the [match needed to name somebody](#settings). A photo without a face is named, and left out. A photo that looks like none of the other photos given for the same person is still used, but named with *check it is the same person*: a photo of somebody else among them would find that person too.

Changed the photos? *Look for them in this video* compares again, without sending the video again.

The photos are only used for this comparison: they are not stored, and nobody is added to People. To recognise somebody on every camera, add them on [People](#people) instead. A person in the video is compared by a few of their looks (the first and the latest ones), so somebody who faced the camera only for a moment in the middle may match a little less well.

Only one frame in every `VIDEO_SAMPLE_FPS` of a second is checked (by default one every half second), so the times are that precise. An unknown person is numbered in the order they appeared; if one of them looked a little like somebody known, it says *possibly* with the name. The frames are kept like every camera photo, for `FRAME_RETENTION_DAYS`; after that the faces say *Photo deleted*.

A clip the browser cannot play is still checked; only its preview is hidden.

## People

The list shows the known people, 100 at a time, with their groups, consent, number of reference photos, visits, when they were last seen (point at it for when they were first seen) and when they were added. *Show more* loads the next 100; next to the title is how many there are. Above the list:

- **Search by name** looks through all of them, also those not shown yet;
- **All groups** shows only the people of one group, or those *In no group*;
- **By name** changes the order: *Seen most recently*, *Most visits* or *Added most recently* first.

*Add a person* and *Add from a ZIP file* at the top right open a form above the list. In each row:

- **Add a person:** a name and one or more photos with only that person on them. The first adds them, the others are added to them. If the face or the name is known already, the page says so; tick *A different person* to add a second person with that name.
- **History:** their visits in Activity.
- **⋯** opens their other actions: *Consent*, *Add a photo* (another photo of them, for example with glasses) and *Remove…*: they are no longer identified and their face data is deleted. Tick the box to also delete their camera photos and their name in Activity. This cannot be undone.

Visits marked *Not this person* do not count for them.

### Groups

Click somebody's *Groups* and tick the groups they belong to; somebody can be in several. There are three to begin with:

- **Blocked:** somebody who should not be there. By default a pop-up with an urgent sound, and the alert is sent;
- **VIP:** somebody to welcome. By default a pop-up without sound, and the alert is sent;
- **Staff:** people who come every day. By default nothing: their visits are recorded, but nobody is alerted;
- **No group:** everybody else. By default the alert is sent, without a pop-up.

Administrators add, rename, order, hide and delete groups on the *Groups* page (see below). Somebody in several groups gets the alerts of the first of them in that order: a person in both Blocked and Staff is treated as blocked.

A visit with several people gets every alert that applies to one of them: a staff member with an unknown person still alerts about the unknown person. *Activity* can show the visits of one group.

### Registered photo

When somebody is added, the face from their first photo is kept as a small photo (256 pixels). It is shown in the list, in the visit window and in pop-ups. It is not used for recognition. It is deleted when the person is removed.

People added before this existed have no registered photo; *Add a photo* keeps one.

## Consent

Recognising somebody's face uses their biometric data. India's Digital Personal Data Protection Act (DPDP), like the GDPR, asks for their consent, and for a record of it. The *Consent* column of People shows whether it is recorded; a notice above the list counts the people without.

- **Record it:** *Consent* under *⋯* in their row: how they gave it (signed a form, online or in an app, said so, another way), for what, and notes such as a form number. Or choose how when you add them.
- **The record:** every entry, newest first, with who recorded it. Entries are never changed.
- **Withdrawn:** *They withdrew consent…* removes them at once: their face data, photos and name in Activity, as *Remove* with *Also delete their camera photos* does. The consent record stays, without notes, as proof.

This helps you keep the record; whether your use of face recognition is lawful is for you and your legal adviser to decide.

## Search by photo

On Activity, click **Find by photo** (or *Search by photo* on the left) and choose a photo of somebody. The search uses the filters chosen on Activity: a person, who, group, camera, source and days. Change a filter and it searches again. *Back to all visits*, or the chip *Face like your photo*, goes back to the list of visits.

The largest face in the photo is compared with:

- the **known people**: who it looks like;
- the faces seen at **visits** of every kind (cameras, photo and video checks, the live view recorded): where and when somebody like this was seen, the best match first.

*Their history* next to a known person chooses them on Activity.

**A match** is how alike two faces are, from 0% to 100%: the same number wherever the dashboard shows one. Comparing a face with the registered people's photos, a match of at least the [match needed to name somebody](#settings) names them. Here, "probably the same person" means that much or more; "possibly" is down to 10 points below that. Each visit keeps the faces it saw for this, until the visit is deleted. Visits from before this was added cannot be searched.

Under a visit with several photos, such as a video, it also says **when that face was on screen**:

- the times, such as `0:03.5–0:09.0`, counted from the visit's first photo: for a video checked on the dashboard, the time into the clip;
- in how many of the visit's photos the face was;
- the face at each time (the first eight).

Click a time or a face to see that photo, with a box on the face and the camera's clock time. The times are of the person whose face matched the photo, also when there were others in the visit. Visits recorded before this was added show no times, and the photos are deleted after `FRAME_RETENTION_DAYS` like all others.

## Add many people from a ZIP file

On People, *Add from a ZIP file*:

- put each person's photos in a folder with their name: `Asha Rao/1.jpg`, `Asha Rao/2.jpg`; or name each photo after the person: `Asha Rao.jpg`, `Asha Rao 2.jpg`;
- JPEG or PNG, one face per photo; at most 500 photos and 200 MB;
- say how they gave consent and confirm that all of them did: it is recorded for each;
- optionally put them all in a group.

Somebody already known by that name and face gets the new photos. The answer lists every file not used, and why: no face, a face like somebody else's, not a photo. Importing the same file again adds nothing twice.

## Settings

Only administrators can change settings. Settings changed here apply to every camera and every worker within a few seconds, without a restart. They are kept in the database, and replace the server's own values from its `.env` file. *Save changes* stays at the bottom of the screen; *Use the server's values* removes the changes, so that the `.env` file decides again. The menu beside them goes to each part.

The **Groups** page lists:

- **Groups:** every group, in order, with how many people are in it. Type in a name to rename it; *↑* and *↓* change the order (Blocked always stays first); *Add group* adds one at the end, with no alerts; *Delete* removes a group, and its people stay in their other groups, or in none, with their visits kept. At most 50 groups, each with its own name (case does not count).
- **Hidden** groups are for people to ignore, such as family at home. Their people raise no alert, not even a pop-up, and are left out of Activity, the overview and the live view (no box is drawn around them). Their visits are still recorded: tick *Show hidden groups* in Activity to see them. A visit with them and somebody else is shown for the other person, and a stranger with them is still alerted. Somebody in a hidden group and a group above it, such as Blocked, is treated as that group, and is not hidden. Blocked itself cannot be hidden.
Settings has:

- **Alerts:** for each group and for people in no group or unknown, whether there is a pop-up, a sound, and whether the alert is sent. Ticking *Sound* ticks *Pop-up* too. A hidden group's rules are kept but greyed out until it is shown again. *Use the server's values* resets the rules of Blocked, VIP, Staff, people in no group and unknown people; the groups you added keep theirs.
- **Animals and things:** the same pop-up, sound and send for each category of things, and **Ignore**, for things always in view such as a parked car or a plant: an ignored kind is not saved with visits and draws no box. *Kinds* opens a category to give one kind rules of its own, such as ignoring your own cat; *Like animals* puts it back. See [Things and animals](things-and-animals.md#rules-watch-keep-or-ignore).
- **Match needed to name somebody:** `MATCH_MIN_SIMILARITY`, as a percentage. Higher gives fewer wrong names but more people shown as unknown. It applies to new photos; visits already recorded keep their names.
- **Keep camera photos for:** `FRAME_RETENTION_DAYS`. The photo storage deletes older photos itself, once a day. 0 keeps them forever.
- **Delete visits of unknown people after:** `UNKNOWN_RETENTION_DAYS`. Visits where nobody was recognised are deleted with their photos and face data, once an hour; in visits with a known person too, only the unknown people's face data goes. 0, the default, keeps them forever. Somebody never named gave no consent, so a short time, such as 30 days, is safer.
- **Set on the server:** what can only be changed in the `.env` file, such as the recognition model.

**Sending alerts:** so far, an alert that is "sent" is written to the server's log (`NOTIFICATION_CHANNEL=log`). No SMS, email or app message goes out yet; the page says so. An alert that is not sent is recorded as *suppressed*.

## Access record

Administrators see in **Access record** who did what, newest first:

- signing in and out, and wrong passwords;
- every change: people added or removed, consent, groups, corrections, settings, accounts;
- looking at a visit's photo or the list of visits, downloading activity, searching by photo;
- what was refused because of a role.

Filter by person, date, or *Changes only*. It is kept for good. The alerts the page asks for every few seconds and the live view's pictures are not recorded: there would be too many.

## Safety

- Everything except the page itself needs signing in. The page loads nothing from other websites, and other websites cannot send requests to it while you are signed in.
- Passwords are kept only as slow hashes (scrypt). The sign-in cookie cannot be read by scripts, is only sent by this site, and only over HTTPS when the dashboard uses HTTPS.
- Anybody with the access key, or an administrator's account, can see everybody's photos and visits, remove anybody, and change the settings. Give everybody else a role that is just enough.
- In the production installation the page can be reached from other devices once `API_ADDRESS=0.0.0.0`, over HTTPS.
- To switch it off, set `DASHBOARD_ENABLED=false`.

The older page `/tools/register` registers people without any sign-in, so it is off in production. Use this one instead.
