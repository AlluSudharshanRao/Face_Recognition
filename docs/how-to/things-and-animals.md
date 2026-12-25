# Things and animals

Besides faces, the worker and the dashboard look for animals, vehicles, things people carry, everyday things, and people whose face cannot be seen (turned away, too far). A visit with only a dog in it is kept like any other, and says so: *A dog at Porch*.

## What it finds

All 80 kinds the model knows, in 12 categories. Activity's filter and the visits name them in this order:

| Category | Kinds |
| -------- | ----- |
| Animals | bird, cat, dog, horse, sheep, cow, elephant, bear, zebra, giraffe |
| People, face not seen | somebody whose face the face model did not find in the photo |
| Vehicles | bicycle, car, motorbike, aeroplane, bus, train, truck, boat |
| Things people carry | backpack, umbrella, handbag, tie, suitcase |
| Street things | traffic light, fire hydrant, stop sign, parking meter, bench |
| Sports things | frisbee, skis, snowboard, sports ball, kite, baseball bat, baseball glove, skateboard, surfboard, tennis racket |
| Kitchen things | bottle, wine glass, cup, fork, knife, spoon, bowl |
| Food | banana, apple, sandwich, orange, broccoli, carrot, hot dog, pizza, donut, cake |
| Furniture | chair, sofa, potted plant, bed, dining table, toilet |
| Electronics | TV, laptop, computer mouse, remote, keyboard, mobile phone |
| Appliances | microwave, oven, toaster, sink, refrigerator |
| Other things | book, clock, vase, scissors, teddy bear, hair drier, toothbrush |

The model is [YOLOX-s](https://github.com/Megvii-BaseDetection/YOLOX) (Megvii, Apache 2.0 licence, so it may be used in a product that is sold), trained on the 80 kinds of the COCO data set. It cannot find parcels or delivery boxes, goats (it may take one for a sheep), monkeys, snakes or guns, and it finds knives and scissors poorly from a camera above the door: those would need another model.

A camera that sees a parked car, a bench or a potted plant all day would name it in every visit: *Mohanlal with a car and a potted plant at Porch*. That is what the [rules](#rules-watch-keep-or-ignore) are for: most everyday things are ignored to begin with, and a parked car can be.

On a Mac with an M processor it takes about 40 ms a photo, beside about 370 ms for six faces.

## Turning it on

`python -m fr_ops model` downloads the model (34 MB) beside the face model, and checks it is the one this project was tested with. The production installation does this on its first start. With the real face model the worker then uses it by itself (`OBJECT_DETECTION=auto`); without the file it logs a warning and goes on with faces only. Set `OBJECT_DETECTION=off` to not look for things at all. All settings are in [Configuration](../configuration.md#environment-variables).

## What is kept

**In a visit**, every kind seen is part of the visit's event (`things` in its `metadata_json`): how many there were in one photo at most, in how many photos, its surest sighting and its box, and when it was first and last seen. `thing_sightings` lists each photo it was in, for its times on screen.

**From a camera without visits** (photos without `visit_id`), a kind is reported once it was in `OBJECT_MIN_FRAMES` photos within `VOTE_WINDOW_SECONDS`, and then not again while it stays: only after it was not seen for `OBJECT_QUIET_SECONDS`. A dog asleep at the door all afternoon is one event. Such an event has the type `object_detection`.

A person whose face was found is left to the face model; only those whose face was not seen are counted as things.

A visit with no face at all, clear or not, has the recognition status `no_face`: one with only things or animals, and also one in which the camera's sensor fired but nothing the models know was seen (the wind, a chair, a falling branch). Such a visit is still kept and sent, with its photos. It is not an unknown visitor: it is not on the *Unknown visitors* page, and it is not deleted with them after `UNKNOWN_RETENTION_DAYS` (its photos are, after `FRAME_RETENTION_DAYS`). The database keeps a row for each kind at each event in `event_things` (migration 20261225_0015), for finding visits by kind.

## On the dashboard

Things get a **light blue, dashed box** with their name and how sure the model is, such as *dog 87%*, and a line of their own in the lists, beside the faces:

- **Live view** and **Check a photo**: in each picture, as the faces. On the live view, *Record to Activity* also sends pictures with an animal or a thing in them, not only those with a face;
- **Check a video**, and a visit opened in **Activity**: each kind has its bar and times on screen, as a person has, with a picture of it at each time. Click one to see that frame with its box;
- **Activity**: each visit has a tag for each kind, such as *Dog ×2*; *Nothing recognised* when its camera sent photos with nothing the models know. The filter **Animals and things** keeps visits with any of them, a whole category (*All animals*), or one kind; it lists only kinds seen so far, with how many visits each;
- **Download as a spreadsheet** has a last column, *animals and things*.

A box is drawn for the surest of each kind in a frame of a video: with two dogs, the list says *Dog ×2*, but the frame of a video shows one box. Live view and photos show every one. The model may call one vehicle a car in some frames and a truck in others; the visit then lists both.

## Rules: watch, keep or ignore

*Settings → Animals and things* says, for each category and, where it differs, for each kind, whether it gets a **pop-up**, a **sound**, whether its alert is **sent**, or whether it is **ignored**. A kind follows its category unless one of its own ticks is changed: open a category with *Kinds*; *Like animals* (or its category) puts a kind back. To begin with:

| Category | Rules |
| -------- | ----- |
| Animals, People (face not seen) | pop-up, sent |
| Vehicles, Things people carry | kept and sent, no pop-up |
| All others | ignored |

An **ignored** kind is as if it were not there: the worker does not save it with the photo or the visit, nor count it for a camera without visits, the live view and *Check a photo* draw no box for it, and it raises nothing. A visit left with nobody and nothing in it is then like any visit in which nothing was recognised: kept and sent, without a pop-up. Visits saved before a kind was ignored keep their tags; their pop-ups still to be shown follow the rules of now.

A visit gets every alert that one of its people or one of its things asks for: *Ravi* in Staff (no alerts) with a dog gets the dog's pop-up. A pop-up raised by a thing is headed with its category (*Animals*). The rules are kept with the other settings (`thing_alerts` in `app_settings`, given by `GET` and changed by `PUT /dashboard/api/settings`, with `thing_catalogue`, the categories and their kinds), apply to every camera within a few seconds, and *Use the server's values* puts them back as above.

Some examples:

- **A parked car** in every visit: *Vehicles* or only *Car* → *Ignore*.
- **Your own cat**: *Animals* stays a pop-up, *Cat* → *Ignore*.
- **A cow at the gate**, to be heard: *Animals* → *Sound*.
- **A bag left in the lobby**: *Suitcase* and *Backpack* → *Pop-up*, rather than all *Things people carry*: people walk past with handbags all day.
- **Someone at the door with their back to the camera**: *People, face not seen* → *Sound*.
