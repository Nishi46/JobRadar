// A taxonomy skill: its name when we know it, the code always (codes are what the API and
// the profile editor speak).
export function SkillName({ code, names }: { code: string; names: ReadonlyMap<string, string> }) {
  const name = names.get(code);
  if (name === undefined) return <code className="font-mono text-xs">{code}</code>;
  return (
    <span>
      {name} <code className="font-mono text-xs text-muted">{code}</code>
    </span>
  );
}
