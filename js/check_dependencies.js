import { execSync } from 'child_process';
import { readdirSync, statSync, existsSync, mkdirSync, readFileSync } from 'fs';
import { join, resolve } from 'path';

/**
 * Dependency Cruiser Runner for JS/TS Projects
 *
 * ARCHITECTURAL ASSUMPTIONS:
 * - Lives in the shared `meta-checks` repository and can be invoked against any JS/TS project root
 *   via `--root <dir>` (defaults to `process.cwd()`).
 * - Expects `.dependency-cruiser.cjs` (or `--config <file>`) in the target project root.
 */

// TODO: Support --json summary output for unified meta-checks reporting.
// TODO: Skip regenerating graphs when source files are unchanged.

function getArgValue(flag, defaultValue) {
    const idx = process.argv.indexOf(flag);
    return idx !== -1 && process.argv[idx + 1] ? process.argv[idx + 1] : defaultValue;
}

const TARGET_ROOT = resolve(getArgValue('--root', process.cwd()));
const OUTPUT_DIR = resolve(TARGET_ROOT, getArgValue('--out', 'dependency-analysis'));
const CONFIG_FILE = resolve(TARGET_ROOT, getArgValue('--config', '.dependency-cruiser.cjs'));
const EMIT_JSON = process.argv.includes('--json');

if (!existsSync(OUTPUT_DIR)) {
    mkdirSync(OUTPUT_DIR, { recursive: true });
}

const modules = readdirSync(TARGET_ROOT).filter(file => {
    return statSync(join(TARGET_ROOT, file)).isDirectory() &&
        !['node_modules', 'dependency-analysis', 'complexity-analysis', 'dist', '.git', 'scripts'].includes(file);
});

const targets = ['', ...modules]; // Empty string for the whole project

function runCommand(command) {
    console.log(`Executing: ${command}`);
    try {
        execSync(command, { cwd: TARGET_ROOT, stdio: 'inherit' });
        return true;
    } catch (error) {
        // dependency-cruiser returns 1 if there are violations
        return false;
    }
}

function checkDotAvailable() {
    try {
        execSync('dot -V', { stdio: 'ignore' });
        return true;
    } catch (e) {
        return false;
    }
}

const isDotAvailable = checkDotAvailable();
if (!isDotAvailable) {
    console.warn('Warning: "dot" command (Graphviz) not found. SVG graphs will be skipped.');
}

for (const target of targets) {
    const targetPath = target || '.';
    const targetName = target || 'project';
    const outputPrefix = target ? `${target}-` : '';

    console.log(`\nAnalyzing ${targetName}...`);

    // Metrics
    runCommand(`npx depcruise ${targetPath} --config "${CONFIG_FILE}" --output-type metrics > "${join(OUTPUT_DIR, `${outputPrefix}metrics.txt`)}" 2>&1`);

    // Violations (Text)
    runCommand(`npx depcruise ${targetPath} --config "${CONFIG_FILE}" > "${join(OUTPUT_DIR, `${outputPrefix}violations.txt`)}" 2>&1`);

    // JSON
    runCommand(`npx depcruise ${targetPath} --config "${CONFIG_FILE}" --output-type json > "${join(OUTPUT_DIR, `${outputPrefix}depcruise.json`)}" 2>&1`);

    // Graph
    if (isDotAvailable) {
        runCommand(`npx depcruise ${targetPath} --focus ${targetPath} --config "${CONFIG_FILE}" --output-type dot | dot -T svg > "${join(OUTPUT_DIR, `${outputPrefix}dependency-graph.svg`)}" 2>&1`);
    }
}

console.log('\nDependency analysis complete.');

// Exit with error if the main project has actual errors (not just warnings)
const mainViolationsPath = join(OUTPUT_DIR, 'violations.txt');
const mainDepcruisePath = join(OUTPUT_DIR, 'depcruise.json');
let errorCount = 0;
let warningCount = 0;
let moduleCount = 0;

if (existsSync(mainDepcruisePath)) {
    try {
        const parsed = JSON.parse(readFileSync(mainDepcruisePath, 'utf8'));
        moduleCount = Array.isArray(parsed.modules) ? parsed.modules.length : 0;
        const summary = parsed.summary || {};
        errorCount = summary.error || 0;
        warningCount = summary.warn || 0;
    } catch (_) {
        // Fallback to violations.txt regex below
    }
}

if (errorCount === 0 && existsSync(mainViolationsPath)) {
    const content = readFileSync(mainViolationsPath, 'utf8');
    // Check for the summary line like "(N errors," where N > 0
    const errorMatch = content.match(/\((\d+) errors/);
    if (errorMatch) {
        errorCount = parseInt(errorMatch[1], 10);
    }
}

if (EMIT_JSON) {
    console.log(JSON.stringify({
        root: TARGET_ROOT,
        outputDir: OUTPUT_DIR,
        modules: moduleCount,
        errors: errorCount,
        warnings: warningCount,
        ok: errorCount === 0
    }, null, 2));
}

if (errorCount > 0) {
    console.error(`Critical dependency errors found: ${errorCount} errors reported.`);
    process.exit(1);
}
