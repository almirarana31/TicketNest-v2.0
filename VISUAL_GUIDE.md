# TicketNest visual guide · v2.0

Design reference for Discord desktop and mobile. Labels below describe the implemented interface. Live screenshots and client verification are pending.

## Ticket management

One bot message stays at the top of the conversation. Its title is “Ticket #42 · Missing cosmetic”. The embed shows text status and priority in addition to its colour, then category, requester, assignee, opened time, first staff reply, latest activity, participant count and recent management events. Human messages update timestamps on a short batch interval. Ticket actions update the existing embed directly.

| State | Colour | Controls |
|---|---|---|
| Open | Teal | Activity, transcript, claim, transfer, priority, close |
| Claimed | Amber | Activity, transcript, unclaim, transfer, priority, close |
| Closing | Grey | Activity, retry close |
| Closed | Grey | Activity, transcript, HTML, TXT, reopen |
| Urgent | Red accent | Same controls as the current state |

Discord shows the same channel controls to viewers of the message. Interaction handlers enforce staff and requester rights. Transfer opens a private member picker. Priority opens a private level picker. Closure opens a reason form.

## Private transcript viewer

The heading identifies the ticket. The details block includes the ticket summary, participant names, metrics, closing information, rating and capture warning. Page content shows author, actor type, timestamps, reply or attachment references and chronological system events. Long entries continue on subsequent pages. The footer shows the current page, selected filter and search indicator.

The first row contains First, Previous, Next, Last and Search. The second row offers All, Staff, Customer and System. The third row offers HTML, TXT, JSON and CSV exports. Boundary buttons are disabled on the first and final pages. The activity viewer uses the same navigation with management events and no transcript tools.

## Audit and closure records

Audit embeds lead with a clear action name and ticket number. They show the actor, timestamp and relevant changes. No conversation messages are included in these embeds.

| Event | Accent |
|---|---|
| Created or reopened | Green |
| Claimed or assigned | Blue |
| Transferred | Purple |
| Priority changed or inactivity warning | Yellow |
| Participant added or removed | Orange |
| Closed | Red |
| Archived or transcript generated | Grey |
| Feedback | Pink |

A closed-ticket card includes the reason, assigned staff, requester, waiting and resolution times, and message counts. It links to the private viewer, activity, HTML/TXT exports and reopen. It shows a rating when available at publication; later feedback has its own audit event and appears when opening the transcript.

The HTML export uses a self-contained dark stylesheet, visible timestamp labels and escaped conversation text. Attachment references link only to approved Discord CDN hosts.
