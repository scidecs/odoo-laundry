# Laundry & Dry Cleaning

Counter orders, barcode tags, plant stages, machine loads, pickup and delivery, packages, monthly invoices and staff pay for
laundries and dry cleaners, inside Odoo. Free, LGPL-3, for Odoo 17, 18, 19 and 20, Community and Enterprise.
Published by [Scidecs](https://www.scidecs.com).

## Install

Copy `scidecs_laundry` into your addons folder, restart Odoo, update the apps list and install **Laundry & Dry Cleaning**.
Invoicing and Inventory are installed with it. Set up a chart of accounts before you take money.
The user *Administrator* gets the role *Laundry Manager*; give roles to others in their user form.

## Set up

1. **Settings > Shops and Plants.** Opening days, express, delivery fee, claim limit, storage fee and the text on the receipt.
2. **Counter.** On an empty database, *Load Starter List* adds services, garments, stages and extras. Set prices and taxes.
3. **Team > Staff.** An Odoo user for everybody who scans or drives, and a pay plan if you use one.
4. **Tags.** Print one, check the size on your label printer (60 x 40 mm) and scan it.
5. **Offers.** Packages, member plans, top-ups and offers, if you use them.

## How it works

- **Counter.** Type a phone number, tap service and garments, press *Receive*. Every piece gets a tag; note stains and damage on it.
- **Scan.** Scan a tag to move it to the next stage, to a chosen stage or to a rack. Packing tells which pieces are still missing.
- **Loads.** Machine, program and tags. Finishing a load moves the pieces on and takes the chemicals from stock.
- **Transfer sheets.** From a shop to the plant and back, or to another cleaner with a cost for each piece.
- **Stops.** Pickups and deliveries by day and time slot. Drivers see their own.
- **Bill.** An order is also its bill. When it is finished and paid, it becomes an Odoo invoice with the same total.
- **Business customers.** Orders wait for the monthly invoice.
- **Pay.** Scans, deliveries and sales create earnings. A statement adds salary and takes off advances. *Confirm* posts a journal entry.

## Rules worth knowing

| Subject | Rule |
|---|---|
| Ready | An order is ready when all its pieces are packed or on a rack |
| One tag, many pieces | A bag or counted linen has one tag. Split it when only a part is ready |
| Rewash | Goes back with a reason and is counted. The work is paid once per piece and stage, unless the shop pays it again |
| Machine | Warns when a load is over its weight, and refuses a second load while one is running |
| Handing over | What goes out must be paid, or be within the credit limit of the customer |
| Paid credit | A customer advance in your accounts. It never expires and can be refunded |
| Extra credit | Lowers the bill like a discount, and may expire |
| Packages | Cover the pieces or kilograms that are left; the rest is charged |
| Claims | The limit is a number of times the cleaning price. Managers approve |
| Reopen a bill | Only after its invoice was cancelled or credited |
| Earnings per kg | Kept exact for each piece, and rounded once on the statement |

## Who can do what

| | Plant or driver | Counter | Manager |
|---|---|---|---|
| Scan, loads, transfer sheets | yes | yes | yes |
| Pickups and deliveries | their own | all | all |
| Customers, orders, payments | no | yes | yes |
| Discount | no | up to the limit of the shop | any |
| Prices, packages, offers | no | read | yes |
| Claims | no | write down | approve and settle |
| Monthly invoices | no | read | yes |
| Staff pay | see their own | see their own | yes |
| Settings, reopen bills | no | no | yes |

## Limits to know about

- No customer app, online booking or online payment. Staff do this in the app.
- WhatsApp opens a chat with the text filled in; somebody presses send. Nothing is sent by itself.
- No connection to washing machines, conveyors or scales. Weights are typed in.
- No route planning. Each address opens in a map.
- Barcodes were read from the printed PDF by a reader program. No real label printer or hand scanner was tried.
- No tax rate is built in. Ask your accountant about tax on advances and prepaid credit.
- Pay statements do not work out social security, income tax or other deductions. Add them as lines, or use a payroll app.
- Prices per piece use the garment list; there is no price by brand or by colour.

## Development

`scripts/make_series.py <17|18|19|20> <dest>` writes the module for one Odoo version. The tests need no demo data.

## Usage reporting and update alerts

After an install or upgrade from Apps, an administrator is asked once for an email or phone number for update alerts and
set-up help. *Skip* sends no contact details and is not asked again.

The app checks once a day for updates and critical fixes and shows them in *Laundry > Updates & Alerts*. The daily
report contains an install ID, the Odoo address, company names and country, Odoo and app versions, user counts, record counts
for this app and an alert contact if you entered one. Never customers, addresses, garments, photos, staff, prices or amounts.
Turn it off on the same screen. Each administrator gets one to-do per new version, removed after the upgrade.
