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
if (existsSync(mainViolationsPath)) {
    const content = readFileSync(mainViolationsPath, 'utf8');
    // Check for the summary line like "(N errors," where N > 0
    const errorMatch = content.match(/\((\d+) errors/);
    if (errorMatch && parseInt(errorMatch[1], 10) > 0) {
        console.error(`Critical dependency errors found: ${errorMatch[1]} errors reported.`);
        process.exit(1);
    }
}
