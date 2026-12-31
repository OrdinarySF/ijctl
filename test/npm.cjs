'use strict'
// Credential-free transport seam: exercise the real file and buffer checks, never load npm or make a request.
const fs = require('node:fs')
const assert = require('node:assert/strict')
const { createHash } = require('node:crypto')
const { publishLocal } = require('../tools/npm.cjs')
const version = '1.2.3'
const filename = `wahr-ijctl-${version}.tgz`
const original = Buffer.from('checked bytes')
const replacement = Buffer.from('changed bytes')
const manifest = {name: '@wahr/ijctl', version}

function fixture () {
  fs.rmSync(filename, {force: true})
  fs.writeFileSync(filename, original, {flag: 'wx'})
  const stat = fs.statSync(filename, {bigint: true})
  return {
    manifest, identity: [stat.dev, stat.ino, stat.ctimeNs].map(String),
    sha256: createHash('sha256').update(original).digest('hex'),
  }
}

async function test () {
  assert.deepEqual(fs.readdirSync('.'), [], 'run via unittest in its empty temporary directory')
  let exchanges = 0
  let uploads = 0
  const oidc = async ({packageName, registry, opts}) => {
    exchanges++
    assert.equal(packageName, manifest.name)
    assert.equal(registry, 'https://registry.npmjs.org/')
    opts['//registry.npmjs.org/:_authToken'] = 'fixture'
  }
  const publish = async (metadata, data, opts) => {
    uploads++
    fs.writeFileSync(filename, replacement)
    assert.deepEqual(data, original) // No path or URL can be resolved inside the publisher.
    assert.equal(metadata, manifest)
    assert.equal(opts.defaultTag, 'latest')
    assert.equal(opts.access, 'public')
    assert.equal(opts.provenance, true)
    assert.equal(opts.ignoreScripts, true)
    assert.equal(opts.fetchRetries, 0)
  }
  const deps = {oidc, publish}
  await assert.rejects(publishLocal({...fixture(), sha256: '0'.repeat(64)}, deps))
  const moved = fixture()
  fs.renameSync(filename, 'previous')
  fs.writeFileSync(filename, original)
  await assert.rejects(publishLocal(moved, deps))
  const linked = fixture()
  fs.renameSync(filename, 'link-source')
  fs.symlinkSync('link-source', filename)
  await assert.rejects(publishLocal(linked, deps))
  assert.equal(exchanges, 0)
  await assert.rejects(publishLocal(fixture(), {oidc: async () => {}, publish}))
  await assert.rejects(publishLocal(fixture(), {publish, oidc: async args => {
    await oidc(args)
    fs.writeFileSync(filename, replacement)
  }}))
  assert.equal(uploads, 0)
  await publishLocal(fixture(), deps)
  assert.equal(uploads, 1)
}

test().catch(error => { console.error(error); process.exitCode = 1 })
