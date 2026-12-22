import type { Register } from 'claude-code'

// Claude Code's own /btw plugin holds each side chat as [{ question, answer }], but saves it to the transcript only when the chat's
// turn ends. This copies it, as each question is asked and answered, to DECK_SIDE_DIR/<session>.json for Session Deck to read.
// It only watches: every write passes on unchanged, and a failure here never reaches the chat.
type Side = { chats: Record<string, unknown>; waiting: Record<string, unknown> }
const seen = new Map<string, Side>() // by session: /clear and /resume go on under another id
let last: Promise<unknown> = Promise.resolve()

// one write at a time and renamed into place, so the deck never reads half a file or an older one last
async function save($: any, session: string) {
  const text = JSON.stringify(seen.get(session) ?? { chats: {}, waiting: {} })
  last = last.then(async () => {
    const dir = await $.env.get('DECK_SIDE_DIR')
    if (!dir) return
    await $.fs.write(`${dir}/${session}.tmp`, text)
    await $.fs.rename(`${dir}/${session}.tmp`, `${dir}/${session}.json`)
  }).catch(() => {})
  await last
}

export const register: Register = on => {
  on('session.start', async ($, e, next) => {
    const r = await next(e)
    await save($, await $.session.id()) // says this session is watched, before anything is asked
    return r
  }).catch(($, e, next) => next(e))

  on('state.set', async ($, e, next) => {
    const r = await next(e)
    if (e.plugin === 'cc-plugin-btw' && e.id !== undefined && (e.key === 'chat' || e.key === 'waiting')) {
      const session = await $.session.id()
      const s = seen.get(session) ?? { chats: {}, waiting: {} }
      seen.set(session, s)
      ;(e.key === 'chat' ? s.chats : s.waiting)[e.id] = e.value ?? null
      await save($, session)
    }
    return r
  }).catch(($, e, next) => next(e))
}
