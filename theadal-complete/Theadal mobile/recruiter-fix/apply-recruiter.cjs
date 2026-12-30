// Run inside the frontend folder:  node recruiter-fix/apply-recruiter.cjs
const fs = require('fs');
const path = require('path');

function change(file, find, replacement, label) {
  const text = fs.readFileSync(file, 'utf8');
  if (!find.test(text)) return console.log('NOT CHANGED (not found or already done):', label);
  if (!fs.existsSync(file + '.bak')) fs.writeFileSync(file + '.bak', text);
  fs.writeFileSync(file, text.replace(find, replacement));
  console.log('Done:', label);
}

fs.copyFileSync(path.join(__dirname, 'recruiter-fixes.css'), 'src/recruiter-fixes.css');
if (!fs.readFileSync('src/main.jsx', 'utf8').includes('recruiter-fixes.css')) {
  change('src/main.jsx', /import \{ startMotion \}/, "import './recruiter-fixes.css';\nimport { startMotion }", 'menu bar and Sign out style');
}
change('src/pages/EmployerPages.jsx', /Open AI Studio/g, 'Recruiter', 'Open AI Studio -> Recruiter');
change('src/pages/EmployerAssistantPage.jsx', /[ \t]*<h2>\s*Hiring Co-Pilot Workspace\s*<\/h2>\r?\n?/, '', 'Co-Pilot Workspace heading removed');
