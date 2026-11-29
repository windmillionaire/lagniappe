import { request } from "./request.ts";

export interface CapturedCoordinates {
	latitude: number;
	longitude: number;
	accuracy: number | null;
}

export type LocationPrecision = "precise" | "approximate";

/**
 * Browsers do not expose a direct "precise vs approximate" permission flag,
 * so we classify fixes using the reported 95% accuracy radius in meters:
 * phone GPS fixes are typically <=100m, while desktop IP/Wi-Fi or OS
 * "Approximate Location" grants are hundreds to thousands of meters wide.
 */
export const PRECISE_LOCATION_MAX_ACCURACY_M = 100;

export function classifyLocationPrecision(
	accuracy: number | null | undefined,
): LocationPrecision {
	if (
		typeof accuracy === "number" &&
		Number.isFinite(accuracy) &&
		accuracy > 0 &&
		accuracy <= PRECISE_LOCATION_MAX_ACCURACY_M
	) {
		return "precise";
	}
	return "approximate";
}

export function formatDistanceMeters(
	meters: number | null | undefined,
): string {
	if (typeof meters !== "number" || !Number.isFinite(meters) || meters < 0) {
		return "";
	}
	if (meters >= 1000) {
		const km = meters / 1000;
		return `${km >= 10 ? Math.round(km) : km.toFixed(1)} km`;
	}
	return `${Math.round(meters)} m`;
}

export interface NearbyPlace {
	id: string;
	name: string;
	address: string;
	primary_type: string;
	distance_m: number | null;
	website: string;
	latitude: number;
	longitude: number;
}

interface NearbyPlacesResponse {
	ok?: boolean;
	places?: NearbyPlace[];
	coordinates?: { latitude: number; longitude: number };
	error?: string;
}

export function captureHighAccuracyLocation(
	timeoutMs = 12000,
): Promise<CapturedCoordinates> {
	return new Promise((resolve, reject) => {
		if (!("geolocation" in navigator)) {
			reject(new Error("Location is not supported in this browser."));
			return;
		}
		navigator.geolocation.getCurrentPosition(
			(position) => {
				resolve({
					latitude: position.coords.latitude,
					longitude: position.coords.longitude,
					accuracy: Number.isFinite(position.coords.accuracy)
						? Math.round(position.coords.accuracy)
						: null,
				});
			},
			(error) => {
				if (error.code === error.PERMISSION_DENIED) {
					reject(
						new Error(
							"Location permission was denied. Allow location access to run this automation.",
						),
					);
					return;
				}
				reject(new Error("Could not determine your current location."));
			},
			{
				enableHighAccuracy: true,
				maximumAge: 0,
				timeout: timeoutMs,
			},
		);
	});
}

export async function fetchNearbyPlaces(
	route: string,
	coords: CapturedCoordinates,
	query?: string,
): Promise<NearbyPlace[]> {
	const body: Record<string, unknown> = {
		latitude: coords.latitude,
		longitude: coords.longitude,
		accuracy: coords.accuracy,
	};
	const cleaned = query?.trim();
	if (cleaned) {
		body.query = cleaned;
	}
	const response = await request.post<NearbyPlacesResponse>(route, body);
	if (!response?.ok || !Array.isArray(response.places)) {
		return [];
	}
	return response.places;
}
