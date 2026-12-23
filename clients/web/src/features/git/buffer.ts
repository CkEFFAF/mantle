import { Buffer } from 'buffer'

// Loaded only inside the repository worker. isomorphic-git uses Node-style byte buffers.
Object.assign(globalThis, { Buffer })
