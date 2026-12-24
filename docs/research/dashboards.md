# What face recognition dashboards offer (December 2026)

Checked on 22 December 2026 from official help pages and documents. The Rhombus and Avigilon pages refused automated reading; what is said about them comes from search excerpts of those pages. ✓ = a source says so, ~ = partly or indirectly, blank = no source found (not proof that it is missing). See also [what competitors offer](competitors.md).

## Features

| Product | Events with face pictures and clip | Search by photo | Groups / watch lists | Several photos per person | Bulk import | Merge duplicates | Strangers to name | Counts and charts | Rules per group and time | Record of who looked | Privacy blur / deleting | Match threshold on the page | Roles |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Verkada | ✓ | ✓ | ✓ | ✓ | | ✓ | ~ | ✓ | ✓ | ✓ | ✓ | | ✓ |
| Rhombus | ✓ | | ✓ | ✓ (5) | ✓ | | ~ | ~ | ✓ | | | ✓ | |
| Avigilon Unity / Alta | ✓ | ✓ | ✓ | | | | ✓ | | ✓ | | ~ | | |
| Hikvision HikCentral | ✓ | ✓ | ✓ | ✓ | ✓ | | ~ | ✓ | ✓ | | | ✓ | |
| Dahua DSS | | ✓ | ✓ | | | | ~ | ✓ | | | | | |
| Frigate 0.16+ | ✓ | | | ✓ | | | ✓ | | ~ | | | ✓ | ✓ |
| UniFi Protect | ✓ | ~ | | | | | | | ✓ | | | | |
| Google Nest | ✓ | | | ✓ | | ✓ | ✓ | | | | | | |
| Ring | ✓ | | ✓ | | | | ✓ | | ✓ | | ✓ | | ✓ |
| Genetec | | | ~ | | | | | | | ✓ | ✓ | | ✓ |
| CompreFace | | ✓ | ✓ | ✓ | | | | | | | | | ✓ |
| AllGoVision | | | ✓ | ✓ | ✓ | | | | | | | | |
| Videonetics | ✓ | | ✓ | | | | | | | | | | |

Milestone and Eagle Eye offer face recognition only through partners' add-ons.

## What nearly all of them have

1. A list of events with the face picture, time and camera; a click shows the photo or clip.
2. Groups of people (VIP, staff, blocked, family) that decide the alerts.
3. Alerts both for somebody known and for a stranger.
4. Search by uploading a photo, with filters for camera, time and group.
5. A match threshold that can be changed (Rhombus 70 % by default, Frigate 0.9).
6. Several photos per person.
7. Roles: somebody who may only look, and somebody who may change things.
8. Removing a person or one of their photos.

## Ideas worth copying

- **"Not this person"** on any match, to correct a mistake with one click (Verkada).
- **A face that looks like somebody known** is offered to be added to them; duplicates are merged with check boxes (Verkada).
- **A record of who looked:** searches by photo, viewed profiles and history are recorded and can be exported (Verkada).
- **Reference photo next to the camera photo** when an alert comes, to check it at a glance (Avigilon).
- **A training screen:** every face picture with its score, to give to a new or known person (Frigate).
- **Strangers grouped by face,** so a stranger who comes often can be named once (FaceID, an add-on for Frigate, 2026).
- **Deleting by itself:** unnamed faces after 30 days; recognition is off until switched on (Ring).
- **Thumbs up and down** on matches; poor faces left out by themselves (Google Nest).
- **A rule shows the past events it would have matched** before it is switched on (UniFi).
- **Bulk import** from a ZIP, where the file name is the person's name (Rhombus, Hikvision).
- **Faces blurred by default;** seeing them needs a permission and is recorded with the reason (Genetec).
- **Adding good new photos by itself** to a person on a watch list (Innovatrics).
- **Unique visitors and how long they stayed** (Rhombus); visitor counts kept a year and exported (Verkada).

## India

- WhatsApp: only Staqu is said to answer questions over WhatsApp, in an interview. None of the global products documents WhatsApp alerts. Schools in Telangana tell parents by SMS.
- Attendance: Matrix COSEC sends SMS and email and has 200+ reports by email on a schedule. Truein connects to payroll, works offline and flags spoofing attempts.
- Languages: only Prama Hikvision's terminals are documented with Hindi and regional voice prompts.
- The DPDP Rules (November 2025, phased over 18 months) ask for a notice with or before asking for consent. For this product that means a consent record per registered person, a notice, and deleting on request.

## Not verified

Green and red boxes, scores on live video, sounds, dark mode and keyboard use are not documented by any of them, although green for known and red for strangers is common. No usable sources were found for Facegate, Tech5, Paravision India, Spectra, IDEMIA India or the Facetagr dashboard.

## Sources

Verkada: [people search](https://help.verkada.com/verkada-cameras/analytics/people-and-vehicle-history-search), [Person of Interest alerts](https://help.verkada.com/verkada-cameras/analytics/create-camera-event-alerts/person-of-interest-alerts), [audit logs](https://help.verkada.com/articles/2729935-audit-logs), [occupancy trends](https://help.verkada.com/en/articles/6787211-occupancy-trends), [face blur](https://www.verkada.com/blog/face-blur-surveillance-footage/) ·
Rhombus: [facial recognition](https://support.rhombussystems.com/hc/en-us/articles/32668973468685-Managing-Facial-Recognition) ·
Avigilon: [Unity manual](https://manuals.plus/avigilon/unity-video-face-recognition-manual), [Motorola Solutions](https://www.motorolasolutions.com/content/dam/msi/docs/Facial_Recognition_ENG.pdf) ·
Hikvision: [comparison groups](https://enpinfo.hikvision.com/hkwsen/unzip/20230830144955_12918_doc/GUID-32307CD5-9EDF-4E58-A0E0-6BD76F06C243.html), [import](https://enpinfo.hikvision.com/hkwsen/unzip/20230830144955_12918_doc/GUID-D41B0630-9479-4512-BC40-7386C45486A5.html), [heat map](https://enpinfo.hikvision.com/hkwsen/unzip/20230830144955_12918_doc/GUID-8F77C9B6-1837-412C-9C78-5C66659103B2.html) ·
Dahua: [Face Recognition 2.0](https://www.dahuasecurity.com/au/products/keyTechnologies/742/62) ·
Frigate: [face recognition](https://docs.frigate.video/configuration/face_recognition), [0.16](https://github.com/blakeblackshear/frigate/discussions/19536) ·
UniFi: [Protect 6.0](https://blog.ui.com/article/introducing-protect-6-0) ·
Google Nest: [familiar faces](https://support.google.com/googlehome/answer/9268625?hl=en) ·
Ring: [Familiar Faces](https://ring.com/gb/en/support/articles/z3yhg/familiar-faces) ·
Genetec: [Privacy Protector](https://www.genetec.com/a/privacy-protector) ·
Innovatrics: [watch list auto-learn](https://www.innovatrics.com/innovatrics-face-recognition-accuracy-soars-threefold-with-watchlist-autolearn/) ·
FaceID: [Home Assistant forum](https://community.home-assistant.io/t/faceid-trainable-face-recognition-for-frigate-with-a-proper-review-ui-home-assistant-app-standalone/1018333) ·
Matrix COSEC: [catalogue](https://www.matrixcomsec.com/wp-content/uploads/2023/06/Matrix-COSEC-Product-Catalogue-Brochure.pdf) ·
Truein: [face attendance](https://truein.com/face-attendance-system/) ·
Staqu: [interview](https://www.electronicsforu.com/electronics-startups/traditional-cctv-cameras-turning-into-intelligent-eyes) ·
DPDP Rules: [PIB](https://pib.gov.in/PressReleasePage.aspx?PRID=2190655)
