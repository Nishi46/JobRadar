import { EmptyState } from "@/components/states";
import { getMarketSkills } from "@/lib/api/client";

// Placeholder: a plain table of skill frequency. The chart and weekly refresh come in M4.
export default async function MarketPage() {
  const market = await getMarketSkills();
  if (market.skills.length === 0) {
    return (
      <EmptyState title="No market data yet">
        Skill counts appear once postings have been extracted.
      </EmptyState>
    );
  }
  return (
    <>
      <h1 className="mb-1 text-xl font-semibold">Skills in demand</h1>
      <p className="mb-4 text-sm text-gray-500">
        Across {market.totalPostings.toLocaleString("en-US")} open postings, as of{" "}
        {market.asOf.slice(0, 10)} (UTC).
      </p>
      <table className="w-full text-left text-sm">
        <thead>
          <tr className="border-b">
            <th className="py-1 font-medium">Skill</th>
            <th className="py-1 text-right font-medium">Postings</th>
          </tr>
        </thead>
        <tbody>
          {market.skills.map((skill) => (
            <tr key={skill.code} className="border-b border-gray-100">
              <td className="py-1">{skill.code}</td>
              <td className="py-1 text-right">{skill.count}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </>
  );
}
