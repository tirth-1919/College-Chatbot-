/**
 * CampusAI Development Runner with Docker Compose
 * Starts PostgreSQL, Redis, Backend API, Worker, and Beat via Docker Compose, then starts frontends
 */

const { spawn, execSync } = require('child_process');
const path = require('path');
const fs = require('fs');

const ROOT_DIR = path.resolve(__dirname, '..');

// Force development environment
process.env.ENVIRONMENT = 'development';

const colors = {
  reset: '\x1b[0m',
  green: '\x1b[32m',
  yellow: '\x1b[33m',
  cyan: '\x1b[36m',
  red: '\x1b[31m',
};

console.log(`
${colors.cyan}${colors.bright}========================================================================${colors.reset}
${colors.cyan}${colors.bright}   AI FAQ COLLEGE CHAT BOT - DOCKER COMPOSE DEV RUNNER           ${colors.reset}
${colors.cyan}${colors.bright}========================================================================${colors.reset}
  ${colors.green}● Backend API (FastAPI):${colors.reset}          http://localhost:8000 (Docker)
  ${colors.green}● Interactive Docs (Swagger):${colors.reset}    http://localhost:8000/docs
  ${colors.green}● PostgreSQL (pgvector):${colors.reset}        localhost:5432 (Docker)
  ${colors.green}● Redis (Celery Broker):${colors.reset}        localhost:6379 (Docker)
  ${colors.green}● Celery Worker:${colors.reset}                Running in Docker
  ${colors.green}● Celery Beat Scheduler:${colors.reset}        Running in Docker
  ${colors.blue}● Student / User Portal:${colors.reset}        http://localhost:3000
  ${colors.magenta}● Admin & Super Admin Portal:${colors.reset}   http://localhost:3001
${colors.cyan}------------------------------------------------------------------------${colors.reset}
  Press ${colors.bright}Ctrl + C${colors.reset} to stop all services.
${colors.cyan}========================================================================${colors.reset}
`);

console.log(`${colors.cyan}Starting PostgreSQL, Redis, Backend API, Worker, and Beat via Docker Compose...${colors.reset}`);

// Parse arguments to check if --open is present
const args = process.argv.slice(2);
const shouldOpen = args.includes('--open');

// Start PostgreSQL, Redis, Backend, and Worker in background
const dbProc = spawn('docker', ['compose', 'up', '-d', 'postgres', 'redis', 'backend', 'worker', 'beat'], {
  cwd: ROOT_DIR,
  shell: true,
  stdio: 'inherit'
});

dbProc.on('close', (code) => {
  if (code === 0) {
    console.log(`${colors.green}PostgreSQL, Redis, Backend API, Worker, and Beat started successfully!${colors.reset}`);

    // Wait for PostgreSQL to be ready
    console.log(`${colors.yellow}Waiting for PostgreSQL to be ready...${colors.reset}`);
    let retries = 0;
    const maxRetries = 30;

    const checkPostgres = setInterval(() => {
      const checkProc = spawn('docker', [
        'exec',
        'college_chatbot_postgres',
        'pg_isready',
        '-U',
        'postgres'
      ], {
        cwd: ROOT_DIR,
        shell: true,
        stdio: 'pipe'
      });

      checkProc.on('close', (checkCode) => {
        if (checkCode === 0) {
          clearInterval(checkPostgres);
          console.log(`${colors.green}PostgreSQL is ready!${colors.reset}`);

          // Run migrations
          console.log(`${colors.yellow}Running database migrations...${colors.reset}`);
          const migrationProc = spawn('node', ['scripts/run-migrations.js'], {
            cwd: ROOT_DIR,
            shell: true,
            stdio: 'inherit'
          });

          migrationProc.on('close', (migrationCode) => {
            if (migrationCode === 0) {
              console.log(`${colors.green}Migrations completed!${colors.reset}`);

              // Seed the database with demo users
              console.log(`${colors.yellow}Seeding database with demo users...${colors.reset}`);
              const SEED_FILE = path.join(ROOT_DIR, 'database', 'seed', 'development_seed.sql');
              const seedContent = fs.readFileSync(SEED_FILE, 'utf8');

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

              seedProc.stdin.write(seedContent);
              seedProc.stdin.end();

              seedProc.on('close', (seedCode) => {
                if (seedCode === 0) {
                  console.log(`${colors.green}Database seeded successfully!${colors.reset}`);
                  console.log(`${colors.yellow}Demo accounts:${colors.reset}`);
                  console.log(`  ${colors.cyan}Super Admin:${colors.reset} superadmin@platform.com / Admin@12345`);
                  console.log(`  ${colors.cyan}College Admin (AIT):${colors.reset} admin@aitindia.in / Admin@12345`);
                  console.log(`  ${colors.cyan}Student:${colors.reset} student@gmail.com / Admin@12345`);
                } else {
                  console.log(`${colors.yellow}Note: Database seeding skipped (may already exist)${colors.reset}`);
                }

                console.log(`${colors.yellow}Starting frontend development servers...${colors.reset}`);

                // Build command args for start-dev.js
                const devArgs = ['--target=user', '--target=admin'];
                if (shouldOpen) {
                  devArgs.push('--open');
                }

                // Start the main dev script with only frontends
                const devProc = spawn('node', ['scripts/start-dev.js', ...devArgs], {
                  cwd: ROOT_DIR,
                  shell: true,
                  stdio: 'inherit'
                });

                devProc.on('close', (code) => {
                  // Stop Docker services when dev servers stop
                  console.log(`${colors.yellow}Stopping Docker services...${colors.reset}`);
                  execSync('docker compose down', { cwd: ROOT_DIR, stdio: 'inherit' });
                  process.exit(code);
                });

                // Handle Ctrl+C
                process.on('SIGINT', () => {
                  console.log(`${colors.yellow}Stopping Docker services...${colors.reset}`);
                  execSync('docker compose down', { cwd: ROOT_DIR, stdio: 'inherit' });
                  process.exit(0);
                });
              });
            } else {
              console.log(`${colors.red}Migrations failed. Continuing anyway...${colors.reset}`);
              console.log(`${colors.yellow}Starting frontend development servers...${colors.reset}`);

              const devArgs = ['--target=user', '--target=admin'];
              if (shouldOpen) {
                devArgs.push('--open');
              }

              const devProc = spawn('node', ['scripts/start-dev.js', ...devArgs], {
                cwd: ROOT_DIR,
                shell: true,
                stdio: 'inherit'
              });

              devProc.on('close', (code) => {
                console.log(`${colors.yellow}Stopping Docker services...${colors.reset}`);
                execSync('docker compose down', { cwd: ROOT_DIR, stdio: 'inherit' });
                process.exit(code);
              });

              process.on('SIGINT', () => {
                console.log(`${colors.yellow}Stopping Docker services...${colors.reset}`);
                execSync('docker compose down', { cwd: ROOT_DIR, stdio: 'inherit' });
                process.exit(0);
              });
            }
          });
        } else {
          retries++;
          if (retries >= maxRetries) {
            clearInterval(checkPostgres);
            console.log(`${colors.red}PostgreSQL did not become ready in time. Continuing anyway...${colors.reset}`);
          }
        }
      });
    }, 1000);
  } else {
    console.log(`${colors.red}Failed to start Docker services. Make sure Docker is running.${colors.reset}`);
    process.exit(1);
  }
});
