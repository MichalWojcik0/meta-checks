import { spawnSync } from 'child_process';
import { existsSync, mkdirSync, readdirSync, readFileSync, statSync, writeFileSync } from 'fs';
import { dirname, join, relative, resolve } from 'path';
import { fileURLToPath } from 'url';

/**
 * Dependency Cruiser Runner for JS/TS Projects
 *
 * ARCHITECTURAL ASSUMPTIONS:
 * - Lives in the shared `meta-checks` repository and can be invoked against any JS/TS project root
 *   via `--root <dir>` (defaults to `process.cwd()`).
 * - Expects `.dependency-cruiser.cjs` (or `--config <file>`) in the target project root.
 */

// TODO(meta-checks): Skip regenerating graphs when source files and config are unchanged (mtime/hash cache).

const IGNORED_DIRS = new Set([
    'node_modules',
    'dependency-analysis',
    'complexity-analysis',
    'dist',
    '.git',
    'scripts',
]);

const MAX_BUFFER_BYTES = 50 * 1024 * 1024;
const SCRIPT_DIR = dirname(fileURLToPath(import.meta.url));

function parseArgs(argv) {
    const options = {
        root: process.cwd(),
        out: 'dependency-analysis',
        config: '.dependency-cruiser.cjs',
        emitJson: false,
    };

    for (let i = 0; i < argv.length; i += 1) {
        const arg = argv[i];
        if (arg === '--json') {
            options.emitJson = true;
            continue;
        }
        const isValueFlag = arg === '--root' || arg === '--out' || arg === '--config';
        if (!isValueFlag) {
            throw new Error(`Unknown argument: ${arg}`);
        }
        const nextVal = argv[i + 1];
        const isMissingValue = !nextVal || nextVal.startsWith('--');
        if (isMissingValue) {
            throw new Error(`Missing value for ${arg}`);
        }
        if (arg === '--root') {
            options.root = nextVal;
        } else if (arg === '--out') {
            options.out = nextVal;
        } else if (arg === '--config') {
            options.config = nextVal;
        }
        i += 1;
    }
    return options;
}

function isPathInsideDir(candidatePath, parentDir) {
    const rel = relative(resolve(parentDir), resolve(candidatePath));
    const isSameOrChild = rel === '' || (!rel.startsWith('..') && !rel.startsWith('/'));
    return isSameOrChild;
}

function resolveDepcruiseInvocation(targetRoot) {
    const localCandidates = [
        join(targetRoot, 'node_modules', 'dependency-cruiser', 'bin', 'dependency-cruise.mjs'),
        join(targetRoot, 'node_modules', 'dependency-cruiser', 'bin', 'dependency-cruise.js'),
        join(SCRIPT_DIR, '..', 'node_modules', 'dependency-cruiser', 'bin', 'dependency-cruise.mjs'),
        join(SCRIPT_DIR, '..', 'node_modules', 'dependency-cruiser', 'bin', 'dependency-cruise.js'),
    ];
    for (const candidate of localCandidates) {
        if (existsSync(candidate)) {
            return { command: process.execPath, prefixArgs: [candidate] };
        }
    }

    const npxCliCandidate = join(dirname(process.execPath), 'node_modules', 'npm', 'bin', 'npx-cli.js');
    if (existsSync(npxCliCandidate)) {
        return { command: process.execPath, prefixArgs: [npxCliCandidate, '--no-install', 'depcruise'] };
    }

    return { command: 'npx', prefixArgs: ['--no-install', 'depcruise'] };
}

function runProcess(command, args, cwd, stdinText = undefined) {
    return spawnSync(command, args, {
        cwd,
        input: stdinText,
        encoding: 'utf8',
        shell: false,
        windowsHide: true,
        maxBuffer: MAX_BUFFER_BYTES,
    });
}

function checkDotAvailable() {
    const res = runProcess('dot', ['-V'], process.cwd());
    const hasDot = !res.error && res.status === 0;
    return hasDot;
}

function listTopLevelModules(targetRoot) {
    const entries = readdirSync(targetRoot, { withFileTypes: true });
    const modules = [];
    for (const entry of entries) {
        const shouldInclude = entry.isDirectory() && !IGNORED_DIRS.has(entry.name);
        if (shouldInclude) {
            modules.push(entry.name);
        }
    }
    modules.sort();
    return modules;
}

function runDepcruiseReport(runner, targetRoot, depcruiseArgs, outputPath, logFn) {
    const fullArgs = [...runner.prefixArgs, ...depcruiseArgs];
    const result = runProcess(runner.command, fullArgs, targetRoot);

    if (result.error) {
        logFn(`Error executing depcruise: ${result.error.message}`);
        return { ok: false, stdout: '' };
    }
    if (result.status === null) {
        logFn('Error: depcruise process terminated abnormally.');
        return { ok: false, stdout: '' };
    }

    // dependency-cruiser returns 1 when violations exist; >= 2 indicates CLI/config failure.
    const isFatalExit = result.status > 1;
    if (result.stderr && result.stderr.trim().length > 0) {
        logFn(result.stderr.trim());
    }
    if (isFatalExit) {
        logFn(`Error: depcruise exited with code ${result.status}.`);
        return { ok: false, stdout: '' };
    }

    const stdoutText = result.stdout || '';
    if (outputPath) {
        writeFileSync(outputPath, stdoutText, 'utf8');
    }
    return { ok: true, stdout: stdoutText };
}

function main() {
    let options;
    try {
        options = parseArgs(process.argv.slice(2));
    } catch (err) {
        console.error(`Argument error: ${err.message}`);
        process.exit(1);
    }

    const logFn = options.emitJson ? console.error : console.log;
    const targetRoot = resolve(options.root);
    const outputDir = resolve(targetRoot, options.out);
    const configFile = resolve(targetRoot, options.config);

    const rootExists = existsSync(targetRoot) && statSync(targetRoot).isDirectory();
    if (!rootExists) {
        console.error(`Error: target root is not a directory: ${targetRoot}`);
        process.exit(1);
    }

    const configExists = existsSync(configFile) && statSync(configFile).isFile();
    if (!configExists) {
        console.error(`Error: config file not found: ${configFile}`);
        process.exit(1);
    }

    const insideGitDir = isPathInsideDir(outputDir, join(targetRoot, '.git'));
    const insideNodeModules = isPathInsideDir(outputDir, join(targetRoot, 'node_modules'));
    if (insideGitDir || insideNodeModules) {
        console.error(`Error: unsafe output directory: ${outputDir}`);
        process.exit(1);
    }

    if (!existsSync(outputDir)) {
        mkdirSync(outputDir, { recursive: true });
    }

    const runner = resolveDepcruiseInvocation(targetRoot);
    const isDotAvailable = checkDotAvailable();
    if (!isDotAvailable) {
        console.error('Warning: "dot" command (Graphviz) not found. SVG graphs will be skipped.');
    }

    const modules = listTopLevelModules(targetRoot);
    const targets = ['', ...modules];
    let runnerFailed = false;

    for (const target of targets) {
        const targetPath = target || '.';
        const targetName = target || 'project';
        const outputPrefix = target ? `${target}-` : '';

        logFn(`\nAnalyzing ${targetName}...`);

        const metricsRes = runDepcruiseReport(
            runner,
            targetRoot,
            [targetPath, '--config', configFile, '--output-type', 'metrics'],
            join(outputDir, `${outputPrefix}metrics.txt`),
            logFn,
        );
        const violationsRes = runDepcruiseReport(
            runner,
            targetRoot,
            [targetPath, '--config', configFile],
            join(outputDir, `${outputPrefix}violations.txt`),
            logFn,
        );
        const jsonRes = runDepcruiseReport(
            runner,
            targetRoot,
            [targetPath, '--config', configFile, '--output-type', 'json'],
            join(outputDir, `${outputPrefix}depcruise.json`),
            logFn,
        );

        const anyFailed = !metricsRes.ok || !violationsRes.ok || !jsonRes.ok;
        if (anyFailed && target === '') {
            runnerFailed = true;
        }

        if (isDotAvailable) {
            const dotRes = runDepcruiseReport(
                runner,
                targetRoot,
                [targetPath, '--focus', targetPath, '--config', configFile, '--output-type', 'dot'],
                null,
                logFn,
            );
            if (dotRes.ok && dotRes.stdout.length > 0) {
                const svgRes = runProcess('dot', ['-Tsvg'], targetRoot, dotRes.stdout);
                if (!svgRes.error && svgRes.status === 0 && svgRes.stdout) {
                    writeFileSync(join(outputDir, `${outputPrefix}dependency-graph.svg`), svgRes.stdout, 'utf8');
                } else {
                    const errMsg = svgRes.error ? svgRes.error.message : (svgRes.stderr || '').trim();
                    logFn(`Warning: Graphviz dot failed for ${targetName}: ${errMsg}`);
                }
            }
        }
    }

    logFn('\nDependency analysis complete.');

    const mainViolationsPath = join(outputDir, 'violations.txt');
    const mainDepcruisePath = join(outputDir, 'depcruise.json');
    let errorCount = 0;
    let warningCount = 0;
    let moduleCount = 0;
    let parsedJsonOk = false;

    if (existsSync(mainDepcruisePath)) {
        try {
            const parsed = JSON.parse(readFileSync(mainDepcruisePath, 'utf8'));
            moduleCount = Array.isArray(parsed.modules) ? parsed.modules.length : 0;
            const summary = parsed.summary || {};
            errorCount = summary.error || 0;
            warningCount = summary.warn || 0;
            parsedJsonOk = true;
        } catch (err) {
            logFn(`Warning: could not parse ${mainDepcruisePath}: ${err.message}`);
        }
    }

    if (!parsedJsonOk && existsSync(mainViolationsPath)) {
        const content = readFileSync(mainViolationsPath, 'utf8');
        const errorMatch = content.match(/\((\d+) errors/);
        if (errorMatch) {
            errorCount = parseInt(errorMatch[1], 10);
        }
    }

    const overallOk = !runnerFailed && parsedJsonOk && errorCount === 0;
    if (options.emitJson) {
        console.log(JSON.stringify({
            root: targetRoot,
            outputDir,
            modules: moduleCount,
            errors: errorCount,
            warnings: warningCount,
            runnerFailed,
            ok: overallOk,
        }, null, 2));
    }

    if (!overallOk) {
        if (errorCount > 0) {
            console.error(`Critical dependency errors found: ${errorCount} errors reported.`);
        } else {
            console.error('Dependency analysis failed to produce a valid report.');
        }
        process.exit(1);
    }
}

main();
