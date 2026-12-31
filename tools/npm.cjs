'use strict'
// Use the exact publishing and Trusted Publishing implementations bundled with our pinned npm.
// npm publish <URL> would fetch again. npm publish <file> would publish the runner's absolute path.
const fs = require('node:fs')
const { createHash } = require('node:crypto')
const { createRequire } = require('node:module')
const registry = 'https://registry.npmjs.org/'
const npmVersion = '11.21.3'

function check (ok) {
  if (!ok) throw new Error('npm release invariant failed')
}

async function publishLocal ({manifest, sha256, identity}, {oidc, publish}) {
  check(manifest.name === '@wahr/ijctl' && /^\d+\.\d+\.\d+$/.test(manifest.version))
  const file = `wahr-ijctl-${manifest.version}.tgz`
  const { O_RDONLY, O_NOFOLLOW, O_NONBLOCK } = fs.constants
  const fd = fs.openSync(file, O_RDONLY | O_NOFOLLOW | O_NONBLOCK)
  function unchanged (stat) {
    check(stat.isFile() && stat.nlink === 1n && stat.size > 0n && stat.size <= 16n * 1024n * 1024n)
    check([stat.dev, stat.ino, stat.ctimeNs].every((field, i) => String(field) === identity[i]))
  }
  let bytes
  try {
    unchanged(fs.fstatSync(fd, {bigint: true}))
    bytes = fs.readFileSync(fd)
    unchanged(fs.fstatSync(fd, {bigint: true}))
    check(createHash('sha256').update(bytes).digest('hex') === sha256)
  } finally {
    fs.closeSync(fd)
  }

  // The in-memory config has no file-backed credentials, registry overrides or token fallback.
  const opts = {registry, npmVersion, defaultTag: 'latest', access: 'public', provenance: true,
    ignoreScripts: true, fetchRetries: 0, retry: {retries: 0}}
  await oidc({packageName: manifest.name, registry, opts, config: new Map()})
  check(opts['//registry.npmjs.org/:_authToken'])
  unchanged(fs.lstatSync(file, {bigint: true}))
  // libnpmpublish builds its attachment and provenance subject from this one Buffer, never the path.
  await publish(manifest, bytes, opts)
}

async function main () {
  const npm = createRequire(process.argv[2])
  check(npm('../package.json').version === npmVersion && npm('libnpmpublish/package.json').version === '11.2.1')
  const request = JSON.parse(fs.readFileSync(0, 'utf8'))
  const {GITHUB_REPOSITORY, GITHUB_REF, GITHUB_SHA, GITHUB_WORKFLOW_REF} = process.env
  check(process.env.RUNNER_ENVIRONMENT === 'github-hosted' && process.env.GITHUB_EVENT_NAME === 'push' &&
    process.env.GITHUB_REPOSITORY_ID === '1517648875' && GITHUB_REPOSITORY === 'OrdinarySF/ijctl' &&
    GITHUB_REF === `refs/tags/v${request.manifest.version}` &&
    GITHUB_WORKFLOW_REF === `${GITHUB_REPOSITORY}/.github/workflows/release.yml@${GITHUB_REF}` &&
    GITHUB_SHA === request.manifest.gitHead && process.env.GITHUB_ACTIONS === 'true')
  await publishLocal(request, {oidc: npm('../lib/utils/oidc.js').oidc, publish: npm('libnpmpublish').publish})
}

if (require.main === module) {
  main().catch(() => {
    // Never print the registry request, OIDC material or service diagnostics.
    console.error('npm publishing failed. Check artifact integrity, trust and registry state before retrying.')
    process.exitCode = 1
  })
}
module.exports = {publishLocal}
