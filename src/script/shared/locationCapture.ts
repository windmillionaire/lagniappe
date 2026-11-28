import { request } from "./request.ts";

export interface CapturedCoordinates {
	latitude: number;
	longitude: number;
	accuracy: number | null;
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
): Promise<NearbyPlace[]> {
	const response = await request.post<NearbyPlacesResponse>(route, {
		latitude: coords.latitude,
		longitude: coords.longitude,
		accuracy: coords.accuracy,
	});
	if (!response?.ok || !Array.isArray(response.places)) {
		return [];
	}
	return response.places;
}
