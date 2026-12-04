const test = require('node:test');
const assert = require('node:assert/strict');
const {
  isTrustedGoogleAuthorizeUrl,
  parseDesktopGoogleCallback,
} = require('./oauth-link');

test('only accepts Google authorization URLs from the expected origin and path', () => {
  assert.equal(
    isTrustedGoogleAuthorizeUrl('https://accounts.google.com/o/oauth2/v2/auth?state=abc'),
    true,
  );
  assert.equal(
    isTrustedGoogleAuthorizeUrl('https://accounts.google.com.evil.test/o/oauth2/v2/auth'),
    false,
  );
  assert.equal(
    isTrustedGoogleAuthorizeUrl('https://accounts.google.com/redirect?to=/o/oauth2/v2/auth'),
    false,
  );
});

test('only accepts the fixed ASURA callback with matching state and a fragment ticket', () => {
  const result = parseDesktopGoogleCallback(
    'asura://auth/callback#state=expected-state&ticket=abcdefghijklmnopqrstuvwxyz1234567890ABCDEFG',
    'expected-state',
  );
  assert.deepEqual(result, { ticket: 'abcdefghijklmnopqrstuvwxyz1234567890ABCDEFG' });
  assert.equal(
    parseDesktopGoogleCallback(
      'asura://auth/callback?ticket=abcdefghijklmnopqrstuvwxyz1234567890ABCDEFG',
      'expected-state',
    ),
    null,
  );
  assert.equal(
    parseDesktopGoogleCallback(
      'asura://auth/callback#state=attacker-state&ticket=abcdefghijklmnopqrstuvwxyz1234567890ABCDEFG',
      'expected-state',
    ),
    null,
  );
});

test('only known callback errors are accepted and no ticket is accepted with an error', () => {
  assert.deepEqual(
    parseDesktopGoogleCallback(
      'asura://auth/callback#state=expected-state&error=oauth_cancelled',
      'expected-state',
    ),
    { error: 'oauth_cancelled' },
  );
  assert.equal(
    parseDesktopGoogleCallback(
      'asura://auth/callback#state=expected-state&error=attacker-value',
      'expected-state',
    ),
    null,
  );
  assert.equal(
    parseDesktopGoogleCallback(
      'asura://auth/callback#state=expected-state&error=oauth_cancelled&ticket=abcdefghijklmnopqrstuvwxyz1234567890ABCDEFG',
      'expected-state',
    ),
    null,
  );
});
