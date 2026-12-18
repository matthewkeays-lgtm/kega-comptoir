// Opens the locked page in a headless browser, types the password, and checks the list shows.
// Usage: PAGE_PASSWORD=... node tools/check_page.js /absolute/path/index.html YYYY-MM-DD
// Prints "PAGE OK ..." or "ERROR: ..." (exit 1). Prints no customer data.
const {chromium} = require('playwright');
(async () => {
  const [file, date] = process.argv.slice(2);
  const pw = process.env.PAGE_PASSWORD;
  if (!file || !date || !pw) { console.log('ERROR: usage: PAGE_PASSWORD=... node check_page.js FILE YYYY-MM-DD'); process.exit(1); }
  const months = ['janvier','février','mars','avril','mai','juin','juillet','août','septembre','octobre','novembre','décembre'];
  const [y, m, d] = date.split('-').map(Number);
  const want = `Mis à jour le ${d} ${months[m - 1]} ${y}.`;
  const b = await chromium.launch();
  try {
    const p = await b.newPage();
    const errors = [];
    p.on('pageerror', e => errors.push(e.message));
    await p.goto('file://' + file);
    await p.fill('#p', pw);
    await p.click('button');
    await p.waitForSelector('#lead', {timeout: 60000});
    await p.waitForTimeout(1500);
    const lead = (await p.textContent('#lead')) || '';
    const cards = await p.$$eval('#ages button', bs => bs.map(x => x.textContent.trim()));
    if (errors.length) throw new Error('script error on the page: ' + errors[0]);
    if (!lead.includes(want)) throw new Error('date line not found (got: ' + lead + ')');
    if (cards.length !== 4) throw new Error('age tiles missing');
    console.log('PAGE OK: ' + lead);
  } catch (e) {
    console.log('ERROR: ' + e.message); process.exitCode = 1;
  } finally { await b.close(); }
})();
