# LanderWare Records | staff admin concept

This is a disposable, standalone preview. Open index.html locally. All example records and saves exist only in memory; a refresh resets them. It does not call APIs, store credentials, or change live data. Keep this fixture out of the production build.

## One home in Admin, not another database

**Records** is a searchable list, individual record, and create/edit workspace. **Data Groups** remains the cross-reference and history view. Add “Open record” or “Edit” deep links from there, rather than adding a second copy of the same record. Use canonical LanderWare IDs for every relationship; display names are labels, not join keys. Store changes once and refer to them from schedules, registrations and reporting.

| Section | What staff maintain | How it gets used |
| --- | --- | --- |
| Courses | Family, variant, delivery method, instruction length, price, active status | Session and offer pickers; common checkout reads the approved terms |
| Add-ons | Eligible course variants, price, required/optional, effective dates | Shared checkout and quotes; keep course-specific rules out of page templates |
| Sessions | Course, instructor, location/room, time, capacity, visibility, roster | Reuse the existing scheduling workflow; show whether it is an offer or committed class |
| People | One person identity, contacts, roles, qualifications, history | Participant and instructor lookups; role and contact data need separate permissions |
| Locations | Address, rooms/resources, capacity, active status | Session picker and the scheduling engine |
| Clients | Organization, contacts, billing defaults and approved codes | Staff booking/invoicing; never expose negotiated terms in public checkout or student email |

Current source audit: Data Groups is read-only. All Classes has a manual add-class form; Person Record displays contact/history but has no editor. The ADMIN Toolbox describes Add-on Catalog Workbench as a separate project, not a linked LanderWare editor. Inventory existing catalog/locations/organizations write authority before connecting any new controls.

## First slice

Start with Courses and Add-ons because calendars, quotes, and the shared checkout all depend on them. Establish staff view/create/edit/archive, exact links and validation. Then connect Sessions to those selectors and reuse existing scheduling checks. Bring People, Locations and Clients into the same shell. No separate catalog per course family.

Production must use server-authorized writes with role checks, collision protection, conflict detection, and a searchable change history. Draft versus publish applies to public-impact changes; show what changes for future offers before publishing. Preserve paid registrations, existing amounts, and issued credentials; archive rather than deleting referenced records. Changes that affect scheduling must run through LanderWare's scheduler and re-publish the affected offers only after commit. No public route, payment, credential, or calendar changes in this draft.

## Preview checks

Run `npm install --no-save --ignore-scripts jsdom` then `node --test editor.test.cjs` from this fixture directory. Automated DOM checks cover entry to all six editors, adding one reusable course and picking it from two linked editors, filtering, canceling, saving, and reset. Authorization, schema and end-to-end live write tests belong to the subsequent production integration.
