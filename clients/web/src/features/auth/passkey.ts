import { api } from '../../api/client'
import { responseData } from '../../api/result'
import type { components } from '../../api/schema'

export function passkeysSupported(): boolean {
  return typeof PublicKeyCredential !== 'undefined'
    && typeof PublicKeyCredential.parseRequestOptionsFromJSON === 'function'
    && typeof navigator.credentials?.get === 'function'
}

export function passkeyEnrollmentSupported(): boolean {
  return passkeysSupported()
    && typeof PublicKeyCredential.parseCreationOptionsFromJSON === 'function'
    && typeof navigator.credentials.create === 'function'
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

export async function enrollPasskey(label: string, headers: { 'Idempotency-Key': string }) {
  const options = responseData(await api.POST('/v1/me/passkeys/options', { headers }))
  const publicKey = PublicKeyCredential.parseCreationOptionsFromJSON(
    options.public_key as unknown as PublicKeyCredentialCreationOptionsJSON,
  )
  const credential = await navigator.credentials.create({ publicKey })
  if (!(credential instanceof PublicKeyCredential)
    || !(credential.response instanceof AuthenticatorAttestationResponse)) {
    throw new Error('Passkey attestation unavailable')
  }
  return responseData(await api.POST('/v1/me/passkeys', {
    body: {
      challenge_id: options.challenge_id,
      ...(label === '' ? {} : { label }),
      credential: {
        id: credential.id,
        rawId: base64url(credential.rawId),
        type: 'public-key',
        response: {
          clientDataJSON: base64url(credential.response.clientDataJSON),
          attestationObject: base64url(credential.response.attestationObject),
        },
      },
    },
  }))
}
