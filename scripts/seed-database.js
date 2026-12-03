/**
 * Seed the PostgreSQL database with development data
 * This script connects to the Docker PostgreSQL and runs the seed SQL
 */

const { spawn } = require('child_process');
const path = require('path');

const ROOT_DIR = path.resolve(__dirname, '..');
const SEED_FILE = path.join(ROOT_DIR, 'database', 'seed', 'development_seed.sql');

const colors = {
  reset: '\x1b[0m',
  green: '\x1b[32m',
  yellow: '\x1b[33m',
  cyan: '\x1b[36m',
  red: '\x1b[31m',
};

console.log(`${colors.cyan}Seeding PostgreSQL database with development data...${colors.reset}`);

// Use docker exec to run psql and apply the seed
const seedProc = spawn('docker', [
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
  stdio: ['pipe', 'inherit', 'inherit']
});

// Read the seed file and pipe it to psql
const fs = require('fs');
const seedContent = fs.readFileSync(SEED_FILE, 'utf8');
seedProc.stdin.write(seedContent);
seedProc.stdin.end();

seedProc.on('close', (code) => {
  if (code === 0) {
    console.log(`${colors.green}Database seeded successfully!${colors.reset}`);
    console.log(`${colors.yellow}Demo accounts created:${colors.reset}`);
    console.log(`  ${colors.cyan}Super Admin:${colors.reset} superadmin@platform.com / Admin@12345`);
    console.log(`  ${colors.cyan}College Admin (AIT):${colors.reset} admin@aitindia.in / Admin@12345`);
    console.log(`  ${colors.cyan}Student:${colors.reset} student@gmail.com / Admin@12345`);
    process.exit(0);
  } else {
    console.log(`${colors.red}Failed to seed database. Make sure Docker is running and PostgreSQL is up.${colors.reset}`);
    process.exit(1);
  }
});
