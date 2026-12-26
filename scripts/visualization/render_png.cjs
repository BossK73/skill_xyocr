// Manual-only helper: render the extracted flowchart SVG files to PNG.
// Dependencies are installed only under build/visualization/.deps by
// build_flowchart.py; npm cache stays in assets/.npm-cache.
const fs = require('node:fs');
const path = require('node:path');
const { Resvg } = require('@resvg/resvg-js');

const inDir = process.argv[2];
const outDir = process.argv[3];
const width = Number(process.argv[4] || 1800);
if (!inDir || !outDir) { console.error('usage: node render_png.cjs <svg-dir> <png-dir> [width]'); process.exit(2); }
fs.mkdirSync(outDir, { recursive: true });
const files = fs.readdirSync(inDir).filter((name) => name.toLowerCase().endsWith('.svg')).sort();
if (!files.length) { console.error('no svg files in ' + inDir); process.exit(1); }
for (const name of files) {
  const source = fs.readFileSync(path.join(inDir, name), 'utf8');
  const png = new Resvg(source, { fitTo: { mode: 'width', value: width }, background: '#ffffff', font: { loadSystemFonts: true, defaultFontFamily: 'Microsoft YaHei' } }).render().asPng();
  const dest = path.join(outDir, name.replace(/\.svg$/i, '.png'));
  fs.writeFileSync(dest, png);
  console.log('rendered ' + path.basename(dest));
}
