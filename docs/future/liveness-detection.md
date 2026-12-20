# Liveness detection (planned)

**Status:** not started. Nothing has been downloaded or implemented.

## Current limit

The system cannot tell a live face from a photo or a screen. Somebody who holds up a picture of a registered person is recognised as that person.

**Until this is solved, do not use a match to unlock anything.** Use matches for notifications only.

## Candidate

Detecting a photo held up to the camera needs an extra model. The candidate is MiniFASNet, as two ONNX files of about 1.7 MB each from [yakhyo/face-anti-spoofing](https://github.com/yakhyo/face-anti-spoofing) (Apache-2.0; original work: [minivision-ai/Silent-Face-Anti-Spoofing](https://github.com/minivision-ai/Silent-Face-Anti-Spoofing)):

| File | Size |
| ---- | ---- |
| `MiniFASNetV2.onnx` | 1,743,581 bytes |
| `MiniFASNetV1SE.onnx` | 1,742,335 bytes |

## Next steps

1. Approve and download the two files; record their checksums.
2. Measure them with the real doorbell camera: live visitors, printed photos, and phone or tablet screens, by day and by night.
3. Decide from those results whether the model is good enough, and which limit to use.
4. Score each face in the worker, next to the quality check, and store the result in the `stage5.match` audit row.
5. Report a suspected photo as its own kind of alert. Never drop it silently: a live visitor can be misjudged.
6. Refuse suspected photos of photos at registration, if the measurements support it.

Even with a model, treat this as a reduced risk and not as proof: a good replay or a mask may still pass. Unlocking a door should need a second factor.
