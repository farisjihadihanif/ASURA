const crypto = require('node:crypto');

const APP_PROTOCOL = 'asura:';
const GOOGLE_AUTHORIZE_ORIGIN = 'https://accounts.google.com';
const GOOGLE_AUTHORIZE_PATH = '/o/oauth2/v2/auth';
const GOOGLE_OAUTH_ERRORS = new Set([
  'oauth_cancelled',
  'oauth_state_invalid',
  'oauth_code_missing',
  'oauth_token_exchange_failed',
  'oauth_identity_invalid',
  'oauth_account_failed',
  'oauth_unavailable',
]);

function secureStringEqual(left, right) {
  const leftBuffer = Buffer.from(String(left || ''));
  const rightBuffer = Buffer.from(String(right || ''));
  return leftBuffer.length === rightBuffer.length && crypto.timingSafeEqual(leftBuffer, rightBuffer);
}

function isTrustedGoogleAuthorizeUrl(value) {
  try {
    const url = new URL(value);
    return (
      url.origin === GOOGLE_AUTHORIZE_ORIGIN &&
      url.pathname === GOOGLE_AUTHORIZE_PATH &&
      !url.username &&
      !url.password
    );
  } catch {
    return false;
  }
}

function parseDesktopGoogleCallback(value, expectedState) {
  let url;
  try {
    url = new URL(value);
  } catch {
    return null;
  }
  if (
    url.protocol !== APP_PROTOCOL ||
    url.hostname !== 'auth' ||
    url.pathname !== '/callback' ||
    url.search ||
    url.username ||
    url.password
  ) {
    return null;
  }

  const fragment = new URLSearchParams(url.hash.slice(1));
  const states = fragment.getAll('state');
  if (states.length !== 1 || !secureStringEqual(states[0], expectedState)) return null;

  const errors = fragment.getAll('error');
  const tickets = fragment.getAll('ticket');
  const entries = [...fragment.keys()];
  if (errors.length === 1 && tickets.length === 0 && entries.length === 2) {
    return GOOGLE_OAUTH_ERRORS.has(errors[0]) ? { error: errors[0] } : null;
  }
  if (
    errors.length === 0 &&
    tickets.length === 1 &&
    entries.length === 2 &&
    /^[A-Za-z0-9_-]{43}$/.test(tickets[0])
  ) {
    return { ticket: tickets[0] };
  }
  return null;
}

module.exports = {
  isTrustedGoogleAuthorizeUrl,
  parseDesktopGoogleCallback,
};
