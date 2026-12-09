let pendingInvitation = ''

export function invitationAfterLogin(code?: string): string {
  if (code !== undefined) pendingInvitation = code
  return pendingInvitation
}
