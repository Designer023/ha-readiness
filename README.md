# Readiness

A Home Assistant integration for household emergency preparedness. It works out how many
days your household (people and pets) could get through a power cut, flood or storm on what
you have, tracks your stock, grab bags and car kit against national guidance, and keeps a
printable muster plan so everyone knows where to go if you're separated.

> Readiness is a planning aid, not official advice. Its targets are taken from public guidance
> (see [NOTICE.md](NOTICE.md)), but your circumstances come first. Check your national and local
> guidance, and call 999/112 in an emergency.

## Features

- **Days covered.** Targets from Swedish, Norwegian, Danish, Finnish, EU and UK guidance, or
  the strictest of them all, scaled to your household and the number of days you choose. The
  weakest critical category sets the headline figure.
- **Who eats what.** Food can be just for, or not for, particular people or pets. Selective
  eaters only count the food you tick for them. Daily must-haves (a child's milk, formula,
  medicines) get their own days-left.
- **Stock.** Batches with best-before dates, used oldest first, with quick-add presets.
- **Barcode scanning.** Scan with the Home Assistant app, a USB or Bluetooth scanner, or a
  camera. New products wait in **To sort**, already looked up on Open Food Facts. Sort each one
  once and it goes straight in from then on.
- **Power.** Power banks, power stations and electric cars. Only the charge above a driving
  reserve counts, and a car only runs mains appliances if it has V2L.
- **Kits.** Grab bags (per person, pets, hospital) and a car boot kit, with seasonal items.
- **Plan.** Important numbers, family and friends, a muster plan (where to go and in what
  order, who collects whom, signal spots and check-in times) and action plans for each kind of
  emergency. Prints a household plan, contact sheets to hand out, and wallet cards.
- **Outage mode.** Follow a plan as a checklist, log what you use, and send the plan to phones.
- **Home Assistant entities.** Sensors (days covered, score, each category, expiring, to sort),
  to-do lists (shopping, maintenance, each kit), a calendar, and notifications (daily alerts and
  a weekly digest).

## Requirements

Home Assistant 2026.8 or newer (tested on 2026.8.3).

## Installation

### HACS (custom repository)

1. In HACS, open the menu (⋮) → **Custom repositories**, and add
   `https://github.com/Designer023/ha-readiness` with the type **Integration**.
2. Find **Readiness** in HACS and download it.
3. Restart Home Assistant.
4. Go to **Settings → Devices & services → Add integration** and choose **Readiness**.
5. Open **Readiness** in the sidebar and start with the Household tab.

### Manual

Copy `custom_components/readiness` into your Home Assistant `config/custom_components/`
folder, restart Home Assistant and add the integration as above.

## Notifications

Go to **Settings → Devices & services → Readiness → Configure** to choose who gets
notifications (notify entities, or mobile app devices for notifications with buttons), the daily
alert time, the weekly digest day and how far ahead to warn about expiry dates.

## Your data

- Everything is stored in your Home Assistant, in `config/.storage/readiness`. The file is
  readable only by Home Assistant's own user, and it's saved so that a power cut can't leave it
  half-written. It's included in Home Assistant backups, so turn those on.
- The only thing sent anywhere is the barcode of a product you scan for the first time, which goes
  to Open Food Facts (or Open Pet Food Facts) to look it up.

## Services

| Service | What it does |
|---|---|
| `readiness.scan_barcode` | Add or use a scanned product (for pantry scanners and automations) |
| `readiness.add_item`, `readiness.restock`, `readiness.consume` | Change stock |
| `readiness.check_kit`, `readiness.complete_task` | Tick off checks and maintenance |
| `readiness.start_outage`, `readiness.end_outage`, `readiness.log` | Outage mode, optionally following a named plan |
| `readiness.send_plan`, `readiness.send_digest`, `readiness.send_alerts` | Send notifications now |
| `readiness.get_status` | Days covered, score, weakest link and shortfalls, as a response |

## Known limitations

- Pre-filled phone numbers and some wording are UK-specific.
- The panel is in English only.
- The Home Assistant app's barcode scanner is reached through the app's messaging bridge, which
  isn't a public API, so a Home Assistant update could break it. The barcode box and camera keep
  working if it does.

## Contributing

Issues and pull requests are welcome: phone numbers and guidance for other countries and
regions, translations, kit templates, generic foods for barcode suggestions, and bug fixes.

Run the tests (plain Python, no Home Assistant needed) from the repository root:

```bash
python3 -m unittest discover -s tests
```

## Licence

MIT, see [LICENSE](LICENSE). Third-party software, data and guidance sources are listed in
[NOTICE.md](NOTICE.md).
