// Configuration and constants
// Correct content types for static files, for browser compatibility
export const CONTENT_TYPES = {
	'.ico': 'image/x-icon',
	'.css': 'text/css',
	'.js': 'application/javascript',
	'.download': 'application/javascript',
	'.png': 'image/png',
	'.jpg': 'image/jpeg',
	'.jpeg': 'image/jpeg',
	'.svg': 'image/svg+xml',
	'.gif': 'image/gif',
	'.woff': 'font/woff',
	'.woff2': 'font/woff2',
	'.ttf': 'font/ttf',
	'.eot': 'application/vnd.ms-fontobject'
};

// Static paths used in the application
export const PATHS = {
	STATIC_ROOT: '/directus/extensions/endpoints/archive/static',
	UPLOADS_ROOT: '/directus/uploads',
	FAVICON: 'Icon/Icon-Textailes-Colour-RGB-Ver.png'
};

// Content Security Policy for the web pages
// Allows inline scripts and styles needed for the UI to work
// blob: is needed for model-viewer to load embedded textures from GLB files
export const CSP_POLICY = "default-src 'self'; script-src 'self' 'unsafe-eval' 'unsafe-inline' https://ajax.googleapis.com; script-src-elem 'self' 'unsafe-inline' https://ajax.googleapis.com https://cdnjs.cloudflare.com; connect-src 'self' https://ajax.googleapis.com https://www.gstatic.com https://cdnjs.cloudflare.com blob:; style-src 'self' 'unsafe-inline' https://cdnjs.cloudflare.com https://fonts.googleapis.com; font-src 'self' https://cdnjs.cloudflare.com https://fonts.gstatic.com; img-src 'self' data: blob:; worker-src 'self' blob:; child-src 'self' blob:;";

// ATON Configuration - REST API v2
export const ATON_CONFIG = {
	BASE_URL: 'http://localhost:8080',      // Change this to your ATON server URL
	API_BASE: '/api/v2',                    // ATON REST API v2 endpoint
	THOTH_PATH: '/a/thoth_v2/',             // THOTH annotator path
	DEFAULT_USER: 'textailes'               // Default user for scene creation
};

// Use Cases for showing cards on collection page and filtering artefacts
export const USE_CASES = [
	{ key: 'all', label: 'All Use Cases', image: 'Icons/Icon-Textailes-Colour-RGB-Ver.png' },
	{ key: '1. ancient and historical textiles from greece', label: '1. Ancient and Historical Textiles From Greece', image: 'Use Case Preview/greek-ancient.jpg' },
	{ key: '2. textiles and textile imprints collection from pompeii', label: '2. Textiles and Textile Imprints Collection from Pompeii', image: 'Use Case Preview/plaster-casts.jpg' },
	{ key: '3. textile imprints of greek bronze age clay sealings in the cms archive in heidelberg', label: '3. Textile Imprints of Greek Bronze Age Clay Sealings in the CMS Archive in Heidelberg', image: 'Use Case Preview/bronze-age.jpg' },
	{ key: '4. funerary textiles from the turku cathedral museum collection', label: '4. Funerary Textiles From the Turku Cathedral Museum Collection', image: 'Use Case Preview/turku-cathedral-museum-collection.png' },
	{ key: '5. the collection from textile museum st. gallen', label: '5. The Collection From Textile Museum St. Gallen', image: 'Use Case Preview/st. gallen.png' },
	{ key: '6. costumes of the opera theatre in rome', label: '6. Costumes of the Opera Theatre in Rome', image: 'Use Case Preview/opera.png' }
];

// Mapping use case numbers to their keys for naming the route
export const USE_CASE_MAP = {
	'1': '1. ancient and historical textiles from greece',
	'2': '2. textiles and textile imprints collection from pompeii',
	'3': '3. textile imprints of greek bronze age clay sealings in the cms archive in heidelberg',
	'4': '4. funerary textiles from the turku cathedral museum collection',
	'5': '5. the collection from textile museum st. gallen',
	'6': '6. costumes of the opera theatre in rome'
};
