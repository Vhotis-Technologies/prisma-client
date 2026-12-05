import { useEffect, useState } from "react";
import { ActivityIndicator, ScrollView, Text, View } from "react-native";
import { useLocalSearchParams } from "expo-router";
import { API_CONFIG } from "@/constants/Config";

type VenueCard = {
  name?: string;
  bayInstructions?: string;
  discountSummary?: string;
  valetDays?: { date: string; startTime: string; endTime: string; slotsRemaining: number }[];
};

/** Deep link prismaclient://v/<slug> and https://prismavalet.com/v/<slug> land here. */
export default function VenueLinkScreen() {
  const { slug } = useLocalSearchParams<{ slug: string }>();
  const [venue, setVenue] = useState<VenueCard | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const code = String(slug || "").trim();
    if (!code) return;
    const base = String(API_CONFIG.customerAppUrl || "").replace(/\/$/, "");
    let cancelled = false;
    void fetch(`${base}/api/v1/valet/lookup/?slug=${encodeURIComponent(code)}`)
      .then(async (response) => {
        if (!response.ok) throw new Error("invalid");
        return response.json() as Promise<{ data?: VenueCard }>;
      })
      .then((body) => {
        if (!cancelled) setVenue(body.data ?? null);
      })
      .catch(() => {
        if (!cancelled) setError("That code is not valid.");
      });
    return () => {
      cancelled = true;
    };
  }, [slug]);

  return (
    <ScrollView contentContainerStyle={{ padding: 24, gap: 12 }}>
      {!venue && !error ? <ActivityIndicator /> : null}
      {error ? <Text>{error}</Text> : null}
      {venue ? (
        <View style={{ gap: 8 }}>
          <Text style={{ fontSize: 28, fontWeight: "700" }}>{venue.name}</Text>
          <Text>{venue.discountSummary}. No travel charge.</Text>
          {venue.bayInstructions ? <Text>{venue.bayInstructions}</Text> : null}
          {(venue.valetDays ?? []).map((day) => (
            <Text key={`${day.date}-${day.startTime}`}>
              {day.date} {day.startTime}–{day.endTime} · {day.slotsRemaining} left
            </Text>
          ))}
          <Text>Leave the car parked. No keys needed. Pay on the website to confirm the slot.</Text>
        </View>
      ) : null}
    </ScrollView>
  );
}
