"use client";

import { useRouter } from "next/navigation";
import { useEffect } from "react";

import { Skeleton } from "@/components/States";
import { useMe } from "@/lib/workspace";

export default function Home() {
  const me = useMe();
  const router = useRouter();
  useEffect(() => {
    if (me.data) {
      const first = me.data.workspaces[0];
      router.replace(first ? `/w/${first.slug}/inbox` : "/login");
    } else if (me.error) router.replace("/login");
  }, [me.data, me.error, router]);
  return <Skeleton rows={4} />;
}
