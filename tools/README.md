# Counter page tools

`index.html` is the locked service counter page ("Commandes spéciales à suivre").
It is rebuilt every morning by a scheduled Claude task from two Ogasys report emails
sent by no-reply@kega.co:

- **Rapport automatique: Commandes en suspens** (fixed-width text attachment), the order dated today
- **Rapport automatique: Analyse des numéros de lots / séries** (Excel attachment), the newest one

```
PAGE_PASSWORD=... python3 -I tools/build_page.py --orders ORDERS --lots LOTS --date YYYY-MM-DD
PAGE_PASSWORD=... node tools/check_page.js "$PWD/index.html" YYYY-MM-DD
```

`build_page.py` unlocks the current page, keeps its layout and supplier list, lists every
special-order lot with stock on hand joined to its customer order, locks it again with a new
salt, and proves the password opens it. It refuses to write anything (prints `ERROR: ...`,
exit 1) when a report is missing columns, cut off, misaligned, or older than the page.
`check_page.js` opens the result in a headless browser with the password and checks the list
and date show.

The password is never stored here: it is passed only through the `PAGE_PASSWORD` environment
variable. The reports, customer names and phone numbers are never committed; they exist only
inside the encrypted page.
