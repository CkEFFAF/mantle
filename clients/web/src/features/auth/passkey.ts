import { api } from '../../api/client'
import type { components } from '../../api/schema'

export function passkeysSupported(): boolean {
  return typeof PublicKeyCredential !== 'undefined'
    && typeof PublicKeyCredential.parseRequestOptionsFromJSON === 'function'
    && typeof navigator.credentials?.get === 'function'
}

function base64url(buffer: ArrayBuffer): string {
  return btoa(Array.from(new Uint8Array(buffer), (value) => String.fromCharCode(value)).join(''))
    .replaceAll('+', '-').replaceAll('/', '_').replace(/=+$/, '')
}

export async function passkeyLogin(): Promise<components['schemas']['LoginReply']> {
  const options = await api.POST('/v1/auth/passkey/options')
  if (options.data === undefined) throw options.error
  const publicKey = PublicKeyCredential.parseRequestOptionsFromJSON(
    options.data.public_key as unknown as PublicKeyCredentialRequestOptionsJSON,
  )
  const credential = await navigator.credentials.get({ publicKey })
  if (!(credential instanceof PublicKeyCredential) || !(credential.response instanceof AuthenticatorAssertionResponse)) {
    throw new Error('Passkey assertion unavailable')
  }
  const assertion = credential.response
  const result = await api.POST('/v1/auth/passkey/login', {
    body: {
      challenge_id: options.data.challenge_id,
      credential: {
        id: credential.id,
        rawId: base64url(credential.rawId),
        type: 'public-key',
        response: {
          clientDataJSON: base64url(assertion.clientDataJSON),
          authenticatorData: base64url(assertion.authenticatorData),
          signature: base64url(assertion.signature),
          userHandle: assertion.userHandle === null ? null : base64url(assertion.userHandle),
        },
      },
    },
  })
  if (result.data === undefined) throw result.error
  return result.data
}
