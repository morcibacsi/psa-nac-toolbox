'use strict';

// The translations of the page (src/i18n.js), one file per language:
// nac/apps/appserver/share/appserver/lang-<code>.json, {"texts": {"<English>": "<translation>"}}.
//
//   npm run lang             what is missing or no longer used in each file
//   npm run lang -- uk       writes lang-uk.json: new texts with an empty translation, in the order
//                            of the sources, and without those no longer used
//
// How to add a language: docs/guides/TRANSLATING.md. test/lang.test.cjs checks the files.
const fs = require('fs');
const path = require('path');
const {parse} = require('@babel/parser');

const SRC = path.join(__dirname, 'src');
const DIR = path.join(__dirname, '../apps/appserver/share/appserver');
const LIMIT = 65000;    // characters: the page takes replies up to 65536 (shared/socketBridge.js)

function constant(node) {
    if (node.type === 'StringLiteral') { return node.value; }
    if (node.type === 'BinaryExpression' && node.operator === '+') { return constant(node.left) + constant(node.right); }
    throw new Error('line ' + node.loc.start.line + ': a text to translate must be a constant');
}

// {English text: true when it has plural forms}, from every t('...'), N('...') and tn(n, '...', '...').
function texts() {
    const found = {};
    fs.readdirSync(SRC).sort().filter(name => /\.jsx?$/.test(name) && name !== 'i18n.js').concat('i18n.js').forEach(name => {
        const tree = parse(fs.readFileSync(path.join(SRC, name), 'utf8'), {sourceType: 'module', plugins: ['jsx']});
        (function walk(node) {
            if (Array.isArray(node)) { node.forEach(walk); return; }
            if (!node || typeof node.type !== 'string') { return; }
            if (node.type === 'CallExpression' && node.callee.type === 'Identifier') {
                const [first, , many] = node.arguments;
                try {
                    if (node.callee.name === 'N') { found[constant(first)] = false; }
                    if (node.callee.name === 't' && /^(StringLiteral|BinaryExpression)$/.test(first.type)) { found[constant(first)] = false; }
                    if (node.callee.name === 'tn') { found[constant(many)] = true; }
                } catch (error) { throw new Error(name + ', ' + error.message); }
            }
            Object.keys(node).forEach(key => { if (key !== 'loc') { walk(node[key]); } });
        })(tree.program);
    });
    return found;
}

const fileOf = lang => path.join(DIR, 'lang-' + lang + '.json');
const languages = () => fs.readdirSync(DIR).map(name => /^lang-([a-z]{2})\.json$/.exec(name)).filter(Boolean).map(m => m[1]);
const read = lang => JSON.parse(fs.readFileSync(fileOf(lang), 'utf8')).texts;
const empty = value => Array.isArray(value) ? !value.length || value.some(form => !form) : !value;
const names = text => (text.match(/\{\w+\}/g) || []).sort().join();

// {missing, unused, wrong} of one language's texts. Missing ones are shown in English.
function check(lang) {
    const known = texts();
    const have = read(lang);
    const wrong = Object.keys(have).filter(key => key in known && !empty(have[key])).filter(key =>
        Array.isArray(have[key]) !== known[key] || [].concat(have[key]).some(form => names(form) !== names(key)));
    if (fs.readFileSync(fileOf(lang), 'utf8').length > LIMIT) { wrong.push('(the file is over ' + LIMIT + ' characters)'); }
    return {missing: Object.keys(known).filter(key => empty(have[key])),
        unused: Object.keys(have).filter(key => !(key in known)), wrong};
}

function update(lang) {
    const known = texts();
    const have = fs.existsSync(fileOf(lang)) ? read(lang) : {};
    const out = {};
    Object.keys(known).forEach(key => { out[key] = have[key] || (known[key] ? [''] : ''); });
    fs.writeFileSync(fileOf(lang), JSON.stringify({texts: out}, null, 1) + '\n');
}

module.exports = {texts, languages, read, check, fileOf};

if (require.main === module) {
    const lang = process.argv[2];
    if (lang && !/^[a-z]{2}$/.test(lang)) { throw new Error('Give the two-letter language code, e.g. uk'); }
    if (lang) { update(lang); }
    (lang ? [lang] : languages()).forEach(code => {
        const result = check(code);
        console.log(code + ': ' + result.missing.length + ' missing, ' + result.unused.length + ' unused, ' +
            result.wrong.length + ' wrong');
        ['missing', 'unused', 'wrong'].forEach(kind => result[kind].forEach(key => console.log('  ' + kind + ': ' + key)));
    });
}
