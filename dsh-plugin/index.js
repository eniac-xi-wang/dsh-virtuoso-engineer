import { readFileSync, readdirSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const skillsRoot = join(dirname(fileURLToPath(import.meta.url)), 'skills');

function parseFrontmatter(text, source) {
  const match = text.match(/^---\r?\n([\s\S]*?)\r?\n---\r?\n?/);
  if (!match) throw new Error(`Missing YAML frontmatter in ${source}`);

  const meta = {};
  for (const line of match[1].split(/\r?\n/)) {
    const field = /^([A-Za-z][A-Za-z0-9_-]*):\s*(.*)$/.exec(line);
    if (!field) continue;
    let value = field[2].trim();
    if (
      value.length >= 2 &&
      ((value.startsWith('"') && value.endsWith('"')) ||
        (value.startsWith("'") && value.endsWith("'")))
    ) {
      value = value.slice(1, -1);
    }
    meta[field[1]] = value;
  }

  if (!meta.name || !meta.description) {
    throw new Error(`Skill ${source} requires a name and description`);
  }
  return { meta, body: text.slice(match[0].length).trimStart() };
}

function loadSkills() {
  const directories = readdirSync(skillsRoot, { withFileTypes: true })
    .filter((entry) => entry.isDirectory())
    .map((entry) => entry.name)
    .sort();

  return directories.map((directory) => {
    const skillDirectory = join(skillsRoot, directory);
    const skillPath = join(skillDirectory, 'SKILL.md');
    const { meta, body } = parseFrontmatter(
      readFileSync(skillPath, 'utf8'),
      skillPath,
    );
    return {
      name: meta.name,
      description: meta.description,
      ...(meta.whenToUse ? { whenToUse: meta.whenToUse } : {}),
      content: body,
      path: skillPath,
      resourceBase: { kind: 'directory', path: skillDirectory },
      source: 'runtime',
      invocation: { modelInvocable: true, userInvocable: true },
    };
  });
}

export const name = 'virtuoso-harness';
export const inject = ['skills'];

export function apply(ctx) {
  for (const skill of loadSkills()) {
    ctx.skills.register(skill);
  }
}
