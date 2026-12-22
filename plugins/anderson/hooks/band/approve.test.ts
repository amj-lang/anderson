import { expect, mock, test } from 'claude-code/testing'

const STATE = (gate: string) => `<!-- STATE:START -->\ntask: demo\nstage: plan_review\ngate: ${gate}\n<!-- STATE:END -->\n`
/** What the engine stamps on a command the person typed. */
const TYPED = { origin: { kind: 'composer' }, presentation: { layout: 'main', columns: 120 } }
const USAGE = { input_tokens: 100, output_tokens: 10, cache_read_input_tokens: 1000, cache_creation_input_tokens: 0 }

/** The engine beneath the plugin: a session in /repo, one task on disk, and a record of what the plugin asked for. */
function world(on: any, { gate = 'human' } = {}) {
  const clock = mock.clock(on)
  const files: Record<string, string> = { '/repo/feature-research/demo/state.md': STATE(gate) }
  const did: string[] = []
  on('session.root', () => ({ value: '/repo' }))
  on('session.cwd', () => ({ value: '/repo' }))
  on('fs.exists', (_: any, e: any) => ({ value: e.path in files }))
  on('fs.read', (_: any, e: any) => { if (!(e.path in files)) throw new Error('ENOENT'); return { value: files[e.path] } })
  on('fs.write', (_: any, e: any) => { files[e.path] = e.text ?? e.content ?? e.data; return { value: undefined } })
  on('ui.toast', (_: any, e: any) => { did.push(`toast ${e.text}`); return { value: undefined } })
  // `{ id }` is the engine's alone to answer, so every clear is refused here: clearThen's own test covers success.
  on('session.load', () => { did.push('clear?'); return { skip: 'test' } })
  on('command.run', (_: any, e: any) => { did.push(`run ${e.command} ${e.args}`); return { text: 'engine' } })
  on('prompt.submit', (_: any, e: any) => ({ text: e.text }))
  on('turn.complete', (_: any, e: any) => ({ text: e.answer }))
  return { clock, files, did }
}

test('approve-plan typed: holds the command, asks for a clear, then runs it once', async ($, on) => {
  const { clock, did } = world(on)
  const r = await $.command.run({ command: 'anderson:approve-plan', args: 'user/demo', ...TYPED } as any)
  expect(r.text).toContain('fresh session')
  expect(did).toEqual([])
  await clock.advance(20_000)
  expect(did[0]).toBe('clear?')
  expect(did.filter(d => d.startsWith('run'))).toEqual(['run anderson:approve-plan user/demo'])
  expect(did.at(-2)).toContain('toast anderson: this session could not be cleared')
})

test('other commands and an unnamed task are left alone', async ($, on) => {
  const { clock, did } = world(on)
  await $.command.run({ command: 'anderson:rework', args: 'demo', ...TYPED } as any)
  await $.command.run({ command: 'anderson:approve-plan', args: '', ...TYPED } as any)
  await clock.advance(5000)
  expect(did).toEqual(['run anderson:rework demo', 'run anderson:approve-plan '])
})

test('approved in words: gate: approved launches one fresh run, and the turn is billed to the main session', async ($, on) => {
  const { clock, files, did } = world(on, { gate: 'approved' })
  await $.prompt.submit({ text: 'look at feature-research/demo/plan.md' } as any)
  const turn = { answer: 'plan approved', reason: 'answer', usage: USAGE } as any
  await $.turn.complete(turn)
  expect(files['/repo/feature-research/demo/state.md']).toContain('gate: none') // used up: nothing can replay it
  await $.turn.complete(turn)
  await clock.advance(20_000)
  expect(did.filter(d => d.startsWith('run'))).toEqual(['run anderson:approve-plan demo'])
  const first = JSON.parse((files['/repo/feature-research/demo/cost.jsonl'] ?? '').split('\n')[0] ?? '{}')
  expect(first).toEqual({ stage: 'orchestrator', seat: 'MAIN', tokens: 1110, billed: 250, start: 0, end: 0 })
})

test('claude -p runs the command as is: nothing would be left to run it after the exit', async ($, on) => {
  const { clock, did } = world(on)
  await $.command.run({ command: 'anderson:approve-plan', args: 'demo', ...TYPED, origin: { kind: 'sdk' } } as any)
  await clock.advance(5000)
  expect(did).toEqual(['run anderson:approve-plan demo'])
})

test('an interrupted turn is not an approval', async ($, on) => {
  const { clock, did } = world(on, { gate: 'approved' })
  await $.prompt.submit({ text: 'look at feature-research/demo/plan.md' } as any)
  await $.turn.complete({ answer: '', reason: 'aborted', usage: USAGE } as any)
  await clock.advance(5000)
  expect(did).toEqual([])
})

test('a human gate launches nothing', async ($, on) => {
  const { clock, did } = world(on, { gate: 'human' })
  await $.prompt.submit({ text: 'look at feature-research/demo/plan.md' } as any)
  await $.turn.complete({ answer: 'ok', reason: 'answer', usage: USAGE } as any)
  await clock.advance(5000)
  expect(did).toEqual([])
})
