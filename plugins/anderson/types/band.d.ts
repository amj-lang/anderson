export type Seat = {
  id: string
  name: string
  model: string
  why?: string
  startedAt: number
  lastAt: number
  act?: string
  doneAt?: number
  verdict?: string
  bad?: boolean
  tokens?: number
  billed?: number
  stage?: string
}

export type Pipe = {
  task: string
  stage: string
  gate?: string
  diffVerdict: string
  seenAt: number
}

declare module 'claude-code' {
  interface PluginState {
    'anderson': { seats: Record<string, Seat>; pipe: Pipe | null; task: string | null; tick: number; tokens: { i: number; o: number } }
  }
}
