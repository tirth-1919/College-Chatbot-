/**
 * Run all database migrations
 * This script applies all SQL migrations in order to the PostgreSQL database
 */

const { spawn } = require('child_process');
const path = require('path');
const fs = require('fs');

const ROOT_DIR = path.resolve(__dirname, '..');
const MIGRATIONS_DIR = path.join(ROOT_DIR, 'database', 'migrations');

const colors = {
  reset: '\x1b[0m',
  green: '\x1b[32m',
  yellow: '\x1b[33m',
  cyan: '\x1b[36m',
  red: '\x1b[31m',
};

console.log(`${colors.cyan}Running database migrations...${colors.reset}`);

// Get all migration files sorted numerically
const migrationFiles = fs.readdirSync(MIGRATIONS_DIR)
  .filter(f => f.endsWith('.sql'))
  .sort();

async function runMigration(migrationFile) {
  return new Promise((resolve, reject) => {
    const migrationPath = path.join(MIGRATIONS_DIR, migrationFile);
    const migrationContent = fs.readFileSync(migrationPath, 'utf8');

    console.log(`${colors.yellow}Applying: ${migrationFile}${colors.reset}`);

    const proc = spawn('docker', [
      'exec',
      '-i',
      'college_chatbot_postgres',
      'psql',
      '-U',
      'postgres',
      '-d',
      'postgres',
      '-f',
      '/dev/stdin'
    ], {
      cwd: ROOT_DIR,
      shell: true,
      stdio: ['pipe', 'pipe', 'pipe']
    });

    proc.stdin.write(migrationContent);
    proc.stdin.end();

    let output = '';
    let errorOutput = '';

    proc.stdout.on('data', (data) => {
      output += data.toString();
    });

    proc.stderr.on('data', (data) => {
      errorOutput += data.toString();
    });

    proc.on('close', (code) => {
      if (code === 0) {
        console.log(`${colors.green}✓ ${migrationFile}${colors.reset}`);
        resolve();
      } else {
        // Check if it's a benign error (like "already exists")
        if (errorOutput.includes('already exists') || errorOutput.includes('does not exist')) {
          console.log(`${colors.yellow}⊘ ${migrationFile} (skipped - already applied)${colors.reset}`);
          resolve();
        } else {
          console.log(`${colors.red}✗ ${migrationFile}${colors.reset}`);
          console.log(errorOutput);
          reject(new Error(`Migration ${migrationFile} failed`));
        }
      }
    });
  });
}

async function runAllMigrations() {
  try {
    for (const file of migrationFiles) {
      await runMigration(file);
    }
    console.log(`${colors.green}All migrations completed successfully!${colors.reset}`);
    process.exit(0);
  } catch (error) {
    console.log(`${colors.red}Migration failed: ${error.message}${colors.reset}`);
    process.exit(1);
  }
}

runAllMigrations();
