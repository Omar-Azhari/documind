import Link from "next/link";

export default function NotFound() {
  return (
    <div className="state state-center" style={{ minHeight: "60vh" }}>
      <h1>Page not found</h1>
      <p>The address does not match any page in DocuMind.</p>
      <Link href="/">Go to your inbox</Link>
    </div>
  );
}
