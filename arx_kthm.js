import fetch from "node-fetch";
import fs from "fs";
//const fs = require("fs");

const portals = [
  "Museums",
  "SimpleGeometriesPortal",
  "HistoricalPortal",
  "NaturalPortal",
  "ZonesPortal",
  "XwrosPortal",
  "MonumentsPortal",
];

const mapServers = [0, 2, 4, 6, 8, 10, 12];

const headers = {
  Accept: "*/*",
  "Accept-Language": "en-US,en;q=0.9",
  Connection: "keep-alive",
  Referer: "https://www.arxaiologikoktimatologio.gov.gr/",
  Origin: "https://www.arxaiologikoktimatologio.gov.gr",
  "User-Agent":
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
};

// Bounding box for entire Greece (Web Mercator)
const bbox = {
  xmin: 2054717.82,
  ymin: 4093727.35,
  xmax: 3341011.11,
  ymax: 5217654.14,
  spatialReference: { wkid: 102100 },
};

// Function to fetch data
async function fetchData(portal, mapServer) {
  const url =
    `https://ops.arxaiologikoktimatologio.gov.gr/arcgisproxyportal/proxy.ashx?https://ops.arxaiologikoktimatologio.gov.gr/arcgis/rest/services/Portal/${portal}/MapServer/${mapServer}/query` +
    `?f=json&returnGeometry=true&spatialRel=esriSpatialRelIntersects&maxAllowableOffset=1` +
    `&geometry=${encodeURIComponent(JSON.stringify(bbox))}` +
    `&geometryType=esriGeometryEnvelope&inSR=102100&outFields=*&outSR=102100`;

  console.log(`Fetching: ${portal} - Layer ${mapServer}`);

  try {
    const response = await fetch(url, { headers });
    const data = await response.json();

    if (response.status !== 200 || data.error) {
      console.log(`❌ Skipping ${portal} - Layer ${mapServer} (Error)`);
      return false; // Stop further requests for this portal if there's a bad request
    }

    // Save data to JSON file
    const fileName = `./data/${portal.toLowerCase()}_${mapServer}.json`;
    fs.writeFileSync(fileName, JSON.stringify(data, null, 2));
    console.log(`✅ Saved: ${fileName}`);

    return true;
  } catch (error) {
    console.error(`Error fetching ${portal} - Layer ${mapServer}:`, error);
    return false;
  }
}

// Main function to iterate portals and map servers
async function main() {
  if (!fs.existsSync("./data")) fs.mkdirSync("./data"); // Create data folder if missing

  for (const portal of portals) {
    for (const mapServer of mapServers) {
      const success = await fetchData(portal, mapServer);
      if (!success) break; // Stop this portal if bad request occurs
    }
  }

  console.log("✅ Finished fetching all data.");
}

// Run the script
main();
