// Optional Playwright tests. All traffic is fulfilled here, including the split view's iframes.
// Run with @playwright/test and Chromium installed, using: playwright test tests/interface.spec.cjs
const { test, expect } = require('@playwright/test');
const path = require('node:path');
const root = path.resolve(__dirname, '..');

test.use({ serviceWorkers: 'block', reducedMotion: 'reduce' });

async function openDeck(page, {allWaiting = false, catchUp = false, agents = []} = {}) {
  const cwd = '/Users/demo/projects/notes';
  const menu = { question: 'Which file should I update?', options: [{ label: 'README.md' }, { label: 'index.html' }] };
  const live = [
    { pane: 'ssh.1', session: 'a', title: 'Write release notes', cwd, attn: 'needs', menu },
    { pane: 'ssh.2', session: 'b', title: 'Review the parser', cwd, working: true },
    { pane: 'ssh.3', session: 'c', title: 'Review the tests', cwd },
  ];
  if (catchUp) Object.assign(live[2], {attn:'done', move:'Review and merge'});
  if (allWaiting) live.forEach((chat, i) => Object.assign(chat, {
    working:false, attn:'needs', menu, mtime:100 - i,
  }));
  const items = ['First request', 'Another request'].map(text => ({kind: 'text', role: 'user', text}));
  const responses = {
    'auth/state': {ts: false},
    config: {home: '/Users/demo', root: cwd, engines: [{id:'claude', label:'Claude', sub:'Claude Code'}]},
    sessions: {live, history:[{session:'old', cwd:'/Users/demo/projects/hidden', title:'Archived project'}]},
    prefs: {pins:[], archived:[], archivedProjects:['hidden']},
    folders: {folders:[cwd]},
    git: {git:false},
    scheduled: {jobs:[], loops:[]},
    artifacts: {artifacts:[]},
    usage: {plans:[{name:'work',status:'available',h5:'40%',week:'12%'},{name:'personal',status:'limited',h5:'100%',week:'93%',until:'Fri 04:00'}], codex:{h5:12,week:40,h5_reset:1797306596,week_reset:1797672681,plan:'team'}},
  };
  const posts = [];
  await page.addInitScript(() => localStorage.setItem('deck', 'fixture'));
  await page.route('**/*', async route => {
    const req = route.request();
    const {origin, pathname} = new URL(req.url());
    if (origin !== 'https://deck.invalid') return route.abort();
    if (pathname === '/deck/') return route.fulfill({path:path.join(root, 'index.html')});
    if (/^\/deck\/vendor\/(marked|purify)\.min\.js$/.test(pathname))
      return route.fulfill({path:path.join(root,'vendor',path.basename(pathname))});
    const api = pathname.slice('/deck/api/'.length);
    if (req.method() !== 'GET') posts.push(api);
    let json = responses[api];
    if (api.startsWith('status/')) json = live.find(s => api === 'status/' + s.pane);
    if (api.startsWith('session/')) json = {items};
    if (api.startsWith('catchup/')) json = {asked:'Fix the parser', where:'Tests pass <b>x</b>', move:'Review and merge', stale:false};
    if (api === 'search') json = {results:[]};
    if (api.startsWith('info/')) json = {agents};
    return json ? route.fulfill({json}) : route.fulfill({status:404, json:{}});
  });
  await page.goto('https://deck.invalid/deck/');
  return posts;
}

// Keep the first request in flight while the user types or switches chats.
async function holdSend(page, status = 200) {
  const requests = [];
  let release;
  const ready = new Promise(resolve => { release = resolve; });
  await page.route('**/api/send', async route => {
    requests.push(route.request().postDataJSON());
    await ready;
    await route.fulfill({status, json:{ok:status === 200}});
  });
  return {requests, release};
}

test('a failed send preserves both messages separately across reload', async ({page}) => {
  await page.setViewportSize({width:390,height:844});
  await openDeck(page);
  const held = await holdSend(page, 503);
  await page.locator('[data-live="ssh.3"]').click();
  const box = page.locator('#ta');
  await box.fill('First message <one>');
  await page.locator('#send').click();
  await box.fill('Second draft');
  held.release();
  await expect(page.locator('#savedDrafts')).toBeVisible();
  const notice = await page.locator('#toast').boundingBox();
  const review = await page.locator('#savedDrafts').boundingBox();
  expect(notice.y + notice.height <= review.y).toEqual(true);
  expect(held.requests.length).toEqual(2);
  expect(held.requests[0].id).toEqual(held.requests[1].id);
  await expect(box).toHaveValue('Second draft');
  await page.reload();
  await expect(box).toHaveValue('Second draft');
  await page.locator('#savedDrafts').click();
  await expect(page.locator('#sbody')).toContainText('First message <one>');
  await page.getByRole('button', {name:'Swap drafts'}).click();
  await expect(box).toHaveValue('First message <one>');
  await box.fill('');
  await page.locator('#savedDrafts').click();
  await page.getByRole('button', {name:'Restore draft'}).click();
  await expect(box).toHaveValue('Second draft');
  await expect(page.locator('#savedDrafts')).toBeHidden();
  expect(held.requests.length).toEqual(2);
});

test('a rejected send after switching restores the original chat without retrying', async ({page}) => {
  await page.setViewportSize({width:390,height:844});
  await openDeck(page);
  const held = await holdSend(page, 409);
  await page.locator('[data-live="ssh.3"]').click();
  const box = page.locator('#ta');
  await box.fill('Message for chat three');
  await page.locator('#send').click();
  await page.locator('#mb').click();
  await page.locator('[data-pane="ssh.2"]').click();
  await box.fill('Separate draft');
  held.release();
  await expect(page.locator('#toast')).toContainText('Review the tests');
  await expect(box).toHaveValue('Separate draft');
  await expect(page.locator('#savedDrafts')).toBeHidden();
  await page.locator('#mb').click();
  await page.locator('[data-pane="ssh.3"]').click();
  await expect(box).toHaveValue('Message for chat three');
  await expect(page.locator('#savedDrafts')).toBeHidden();
  expect(held.requests.length).toEqual(1);
});

test('a failed send with an empty composer restores the message without duplicating it', async ({page}) => {
  await page.setViewportSize({width:390,height:844});
  await openDeck(page);
  const held = await holdSend(page, 503);
  await page.locator('[data-live="ssh.3"]').click();
  const box = page.locator('#ta');
  await box.fill('Keep me');
  await page.locator('#send').click();
  await expect(box).toHaveValue('');
  held.release();
  await expect(box).toHaveValue('Keep me');
  await expect(page.locator('#savedDrafts')).toBeHidden();
  await page.reload();
  await expect(box).toHaveValue('Keep me');
  expect(held.requests.length).toEqual(2);
});

test('a slow send locks only its own chat, including after switching back', async ({page}) => {
  await page.setViewportSize({width:390,height:844});
  await openDeck(page);
  const held = await holdSend(page);
  const answers = [];
  await page.route('**/api/choose', route => {
    answers.push(route.request().postDataJSON().text);
    return route.fulfill({json:{ok:true}});
  });
  await page.locator('[data-live="ssh.3"]').click();
  const box = page.locator('#ta'), send = page.locator('#send');
  await box.fill('Background message');
  await send.click();
  await page.locator('#nextWait').click();
  await expect(page.locator('#menu')).toBeVisible();
  await box.fill('Choose the README');
  await expect(send).toBeEnabled();
  await send.click();
  await expect(box).toHaveValue('');
  expect(answers).toEqual(['Choose the README']);
  await page.locator('#mb').click();
  await page.locator('[data-pane="ssh.3"]').click();
  await box.fill('Next message');
  await expect(send).toBeDisabled();
  // Enter inserts a line on phones. On desktop it must respect the pending send.
  const mobile = await page.evaluate(() => /Mobi/.test(navigator.userAgent));
  await box.press('Enter');
  held.release();
  await expect(send).toBeEnabled();
  await expect(box).toHaveValue(mobile ? 'Next message\n' : 'Next message');
  expect(held.requests.length).toEqual(1);
});

test('waiting shortcut visits every unanswered question before wrapping', async ({page}) => {
  await page.setViewportSize({width:390,height:844});
  const posts = await openDeck(page, {allWaiting:true});
  await page.locator('[data-live="ssh.1"]').click();
  for (const title of ['Review the parser', 'Review the tests', 'Write release notes']) {
    await expect(page.locator('#nextWait')).toContainText('2 waiting');
    await page.locator('#nextWait').click();
    await expect(page.locator('#title')).toContainText(title);
  }
  expect(posts).toEqual([]);
});

test('phone remembers an explicit return to Sessions and a later chat selection', async ({page}) => {
  await page.setViewportSize({width:390,height:844});
  await openDeck(page);
  await page.locator('[data-live="ssh.2"]').click();
  await page.locator('#mb').click();
  await page.locator('[data-nav=sessions]').click();
  await expect(page.locator('.entry')).toHaveCount(3);
  await page.reload();
  await expect(page.locator('.entry')).toHaveCount(3);
  await page.locator('[data-live="ssh.3"]').click();
  await page.reload();
  await expect(page.locator('#title')).toContainText('Review the tests');
});

test('desktop reload keeps Sessions in the chosen column beside the other chat', async ({page}) => {
  await page.setViewportSize({width:1600,height:900});
  await openDeck(page);
  const cols = page.frameLocator('#cols iframe');
  await cols.first().locator('[data-live="ssh.2"]').click();
  await cols.first().locator('#csp').click();
  await cols.nth(1).locator('[data-live="ssh.1"]').click();
  await expect(cols.nth(1).locator('#menu')).toBeVisible();
  await page.locator('[data-nav=sessions]').click();
  await expect(cols.nth(1).locator('.entry')).toHaveCount(3);
  await page.reload();
  await expect(page.locator('#cols iframe')).toHaveCount(2);
  await expect(cols.first().locator('#title')).toContainText('Review the parser');
  await expect(cols.nth(1).locator('.entry')).toHaveCount(3);
  await expect(page.locator('.colw').nth(1)).toHaveClass(/\bon\b/);
});

test('desktop keeps the original attachment when a resize unloads its column mid-upload', async ({page}) => {
  await page.setViewportSize({width:1600,height:900});
  await openDeck(page);
  let release;
  const ready = new Promise(resolve => { release = resolve; });
  await page.route('**/api/upload?*', async route => {
    await ready;
    await route.fulfill({json:{path:'/tmp/resize.txt',size:4}});
  });
  const cols = page.frameLocator('#cols iframe');
  const left = cols.first(), right = cols.nth(1);
  await left.locator('[data-live="ssh.2"]').click();
  await left.locator('#ta').fill('Parser draft');
  await left.locator('#fi').setInputFiles({
    name:'resize.txt', mimeType:'text/plain', buffer:Buffer.from('test'),
  });
  await expect(left.locator('#att')).toContainText('resize.txt');
  await left.locator('#csp').click();
  await right.locator('[data-live="ssh.3"]').click();
  await right.locator('#ta').fill('Tests draft');
  await page.setViewportSize({width:1200,height:800});
  await expect(page.locator('#cols iframe')).toHaveCount(1);
  await expect(left.locator('#ta')).toHaveValue('Tests draft');
  await expect(left.locator('#att')).toBeHidden();
  release();
  await page.setViewportSize({width:1600,height:900});
  await expect(right.locator('#ta')).toHaveValue('Parser draft');
  await expect(right.locator('#att')).toContainText('resize.txt');
  await expect(right.locator('#att')).not.toContainText('%');
  await expect(right.locator('#send')).toBeEnabled();
  await expect(left.locator('#att')).toBeHidden();
  await right.locator('#att button').click();
  await expect(right.locator('#att')).toBeHidden();
});

test('phone switches between a working session and a pending question without sending', async ({page}) => {
  await page.setViewportSize({width:390,height:844});
  const posts = await openDeck(page);
  await expect(page.locator('.entry').first()).toContainText('Which file');
  await page.locator('[data-view=work]').click();
  await expect(page.locator('.entry')).toHaveCount(1);
  await page.locator('.entry').click();
  await page.locator('#ta').fill('Draft for the parser');
  await page.locator('#nextWait').click();
  await expect(page.locator('#menu')).toContainText('README.md');
  await expect(page.locator('#ta')).toHaveValue('');
  await page.locator('#mb').click();
  await page.locator('[data-pane="ssh.2"]').click();
  await expect(page.locator('#ta')).toHaveValue('Draft for the parser');
  await page.locator('#turns').click();
  await page.locator('#turnFilter').fill('First');
  await expect(page.locator('#turnList button')).toHaveCount(1);
  await page.locator('#turnFilter').press('Enter');
  await expect(page.locator('#sheet')).toBeHidden();
  expect(posts).toEqual([]);
});

test('desktop overview follows the focused column and honours archived projects', async ({page}) => {
  await page.setViewportSize({width:1600,height:900});
  const posts = await openDeck(page);
  const cols = page.frameLocator('#cols iframe');
  const first = cols.first();
  await expect(first.locator('.entry')).toHaveCount(3);
  await first.locator('[data-live="ssh.2"]').click();
  await first.locator('#csp').click();
  await expect(page.locator('#cols iframe')).toHaveCount(2);
  await cols.nth(1).locator('[data-live="ssh.1"]').click();
  await expect(cols.nth(1).locator('#menu')).toBeVisible();
  await first.locator('#nextWait').click();
  await expect(page.locator('.colw').nth(1)).toHaveClass(/\bon\b/);
  await expect(first.locator('#title')).toContainText('Review the parser');
  expect(posts).toEqual([]);
});

test('delayed transcript matches keep the keyboard selection', async ({page}) => {
  await page.setViewportSize({width:840,height:850});
  const posts = await openDeck(page);
  let finish;
  const ready = new Promise(resolve => { finish = resolve; });
  await page.route('**/api/search?*', async route => {
    await ready;
    await route.fulfill({json:{results:[]}});
  });
  await page.locator('#mb').click();
  const q = page.locator('#q');
  await q.fill('Review');
  await q.press('ArrowDown');
  await q.press('ArrowDown');
  await expect(page.locator('.keypick')).toContainText('Review the tests');
  finish();
  await expect(page.locator('#dl')).not.toContainText('Searching messages');
  await q.press('Enter');
  await expect(page.locator('#title')).toContainText('Review the tests');
  expect(posts).toEqual([]);
});

test('an upload that finishes after switching chats stays with its original draft', async ({page}) => {
  await page.setViewportSize({width:390,height:844});
  const posts = await openDeck(page);
  let release;
  const ready = new Promise(resolve => { release = resolve; });
  await page.route('**/api/upload?*', async route => {
    await ready;
    await route.fulfill({json:{path:'/tmp/example.txt', size:4}});
  });
  await page.locator('[data-live="ssh.3"]').click();
  await page.locator('#fi').setInputFiles({
    name:'example.txt', mimeType:'text/plain', buffer:Buffer.from('test'),
  });
  await expect(page.locator('#att')).toContainText('example.txt');
  await page.locator('#mb').click();
  await page.locator('[data-pane="ssh.2"]').click();
  await expect(page.locator('#att')).toBeHidden();
  const completed = page.waitForResponse('**/api/upload?*');
  release();
  await completed;
  await expect(page.locator('#att')).toBeHidden();
  await page.locator('#mb').click();
  await page.locator('[data-pane="ssh.3"]').click();
  await expect(page.locator('#att')).toContainText('example.txt');
  await expect(page.locator('#att')).not.toContainText('%');
  expect(posts).toEqual([]);
});

test('catch-up line shows in the list', async ({page}) => {
  await page.setViewportSize({width: 390, height: 844});
  await openDeck(page, {catchUp: true});
  await expect(page.locator('[data-live="ssh.3"]')).toContainText('Review and merge');
  await page.locator('[data-live="ssh.2"]').click();
  await page.locator('#mb').click();
  await expect(page.locator('[data-pane="ssh.3"]')).toContainText('Review and merge');
});

test('catch-up card shows for a chat with news and hides on ×', async ({page}) => {
  await page.setViewportSize({width: 375, height: 700});
  await openDeck(page, {catchUp: true});
  await page.locator('[data-live="ssh.2"]').click();
  await expect(page.locator('#title')).toContainText('Review the parser');
  await expect(page.locator('#catch')).toBeHidden();
  await page.locator('#mb').click();
  await page.locator('[data-pane="ssh.3"]').click();
  await expect(page.locator('#catch')).toContainText('Your move');
  await expect(page.locator('#catch b')).toHaveCount(0);
  await page.screenshot({path: process.env.SHOT || 'catchup-card.png'});
  await page.locator('#catch button').click();
  await expect(page.locator('#catch')).toBeHidden();
});

test('a Workflow run groups its agents, counts only agents, and opens them read-only', async ({page}) => {
  await page.setViewportSize({width:390,height:844});
  const t = '2026-12-17T10:00:00Z', run = 'wf_1234abcd-5ef';
  await openDeck(page, {agents: [
    {id:run, desc:'Workflow: build-it', group:1, parent:null, running:true, first:t, last:t, tools:4, total:900},
    {id:'bbb222', desc:'Reconcile plan', parent:run, wf:1, phase:'Reconcile', running:true, first:t, last:t, tools:2, total:500},
    {id:'aaa111', desc:'Gate check', parent:run, wf:1, phase:'Gate', running:false, first:t, last:t, tools:2, total:400},
    {id:'ccc333', desc:'Plain agent', parent:null, running:false, first:t, last:t, tools:1, total:15},
  ]});
  await page.locator('[data-live="ssh.3"]').click();
  await expect(page.locator('#sbn')).toHaveText('1');
  await page.locator('#sab').click();
  await expect(page.locator('#rps')).toHaveText('1 running of 3');
  const group = page.locator(`#rpl .agr[data-a="${run}"]`);
  await group.click();
  await expect(page.locator('#rpl .agr[data-a="bbb222"]')).toContainText('Reconcile · ');
  await group.click();  // a group only folds: it has no transcript to open
  await expect(page.locator('#rpl .agr[data-a="bbb222"]')).toHaveCount(0);
  await expect(page.locator('#rp')).toHaveClass(/on/);
  await group.click();
  await page.locator('#rpl .agr[data-a="bbb222"]').click();
  await expect(page.locator('#title')).toHaveText('Subagent: Reconcile plan');
  await expect(page.locator('#foot')).toBeHidden();
});

// Side questions: `side` is what /api/btw answers for chat b, changed as the test goes; chat c has none.
const openChatB = async page => { await page.waitForFunction(() => live.length); await page.evaluate(() => open_(live.find(s => s.session === 'b'))); };
async function openSide(page, side) {
  const asked = [];
  await page.setViewportSize({width: 800, height: 900});  // one chat, not the desktop's columns
  await openDeck(page);
  await page.route(/\/api\/btw/, async route => {
    const {pathname} = new URL(route.request().url());
    if (route.request().method() === 'POST') { asked.push(route.request().postDataJSON()); return route.fulfill({json: {ok: true}}); }
    return route.fulfill({json: pathname.endsWith('/b') ? side : {chats: [], live: false, panel: false, term: null}});
  });
  await openChatB(page);
  await page.locator('#btb').click();
  return asked;
}
const ask = async (page, text) => { await page.locator('#bpa').fill(text); await page.locator('#bpa').press('Enter'); await expect(page.locator('#bpl')).toContainText(text); };
const QA = 'C1-5 filter and calendar retest';

test('an answer still on the terminal is never put under a later side question', async ({page}) => {
  const side = {chats: [], live: false, panel: true, term: null};
  await openSide(page, side);
  await ask(page, 'What changed in 986?');
  side.term = {q: 'What changed in 986?', a: QA, more: true, answering: true};
  await expect(page.locator('#bpl')).toContainText(QA);
  await ask(page, 'Is the inbox safe?');
  side.term = {q: '', cut: true, a: 'C1-11 calendar fragment', more: true, answering: false};  // scrolled: no question in view
  await expect(page.locator('#bpl details.bpc')).toBeAttached();
  const text = await page.locator('#bpl').innerText();
  expect(text.indexOf(QA)).toBeGreaterThan(text.indexOf('What changed in 986?'));  // the first keeps its answer
  expect(text.indexOf(QA)).toBeLessThan(text.indexOf('Is the inbox safe?'));
  expect(text.slice(text.indexOf('Is the inbox safe?'))).not.toContain('C1-11');
  await expect(page.locator('#bpl')).not.toContainText('Check the terminal');
});

test('live side answers show under their own questions, whatever the terminal shows', async ({page}) => {
  const side = {chats: [], live: true, panel: true, term: {q: '', cut: true, a: 'C1-11 calendar fragment', more: true, answering: true}};
  await openSide(page, side);
  await ask(page, 'What changed in 986?');
  await ask(page, 'Is the inbox safe?');
  side.chats = [{id: 'btw-1', items: [{q: 'What changed in 986?', a: QA}, {q: 'Is the inbox safe?', a: null, waiting: true}]}];
  await expect(page.locator('#bpl .u')).toHaveText(['What changed in 986?', 'Is the inbox safe?']);
  await expect(page.locator('#bpl .a')).toHaveText([QA, 'Answering…']);
  side.chats = [{id: 'btw-1', items: [{q: 'What changed in 986?', a: QA}, {q: 'Is the inbox safe?', a: 'Yes, it is.'}]}];
  await expect(page.locator('#bpl .a')).toHaveText([QA, 'Yes, it is.']);
  await expect(page.locator('#bpl')).not.toContainText('C1-11');
});

test('opening another chat takes the side questions away at once, and they come back with their chat', async ({page}) => {
  await openSide(page, {chats: [], live: false, panel: true, term: null});
  await ask(page, 'What changed in 986?');
  const now = await page.evaluate(() => { open_(live.find(s => s.session === 'c')); return [cur.session, bOpen, document.getElementById('bp').classList.contains('on')]; });
  expect(now).toEqual(['c', false, false]);
  await page.locator('#btb').click();
  await expect(page.locator('#bpl')).not.toContainText('986');
  await page.evaluate(() => open_(live.find(s => s.session === 'b')));
  await page.locator('#btb').click();
  await expect(page.locator('#bpl')).toContainText('What changed in 986?');
});

test('a background command shows what it has printed', async ({page}) => {
  await page.setViewportSize({width: 800, height: 900});
  await openDeck(page);
  await page.route(/\/api\/procs\//, route => route.fulfill({json: {procs: [{pid: 9, secs: 60, cpu: 5, mem: 100, cmd: 'scripts/test.sh', kids: [], out: {text: 'Suite A passed\n<b>12</b> of 40 passed', ago: 3}}], helpers: [], agents: [], shells: 1, cores: 8}}));
  await page.route(/\/api\/info\//, route => route.fulfill({json: {agents: [], cwd: '/Users/demo/projects/notes', session: 'b'}}));
  await openChatB(page);
  await page.locator('#title').click();
  await expect(page.locator('.bgo')).toHaveText('<b>12</b> of 40 passed');
  await page.locator('#bgp [data-x="9"]').click();
  await expect(page.locator('.bgt')).toContainText('Suite A passed');
});
