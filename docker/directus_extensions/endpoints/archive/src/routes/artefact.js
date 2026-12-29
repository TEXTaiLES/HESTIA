import { CSP_POLICY, USE_CASES } from '../utils/constants.js';
import { userIsAuthenticated, userHasPermission, userIsAdmin } from '../utils/auth.js';
import { renderLoginPage } from '../templates/login.js';
import { render401Page } from '../templates/error.js';
import { renderNavbar } from '../templates/navbar.js';
import { renderHtmlPage, renderFooter } from '../templates/layout.js';

export default (router, { services, database }) => {
	const { AuthenticationService, ItemsService } = services;

	router.get('/artefacts/:id', async (req, res) => {
		try {
            // Set response headers.
            res.set('Content-Type', 'text/html');
            res.set('Content-Security-Policy', CSP_POLICY);

            // If the user is not authenticated, show the login message.
            const isAuthenticated = await userIsAuthenticated(req, res, AuthenticationService);
            if (!isAuthenticated) {
                const html = renderLoginPage({
                    navbar: 'collections',
                    title: 'Collections',
                    subtitle: 'Explore Our Cultural Heritage Archive',
                });
                return res.send(html);
            }

			// Artefacts require read permission; redirect to 401 if not allowed.
			const canRead = await userHasPermission(req, res, ItemsService, 'artefacts', 'read');
			if (!canRead) {
				return res.status(401).send(render401Page({ activePage: 'collections' }));
			}

			const isAdmin = await userIsAdmin(req, res, ItemsService);

            // Build the Artefact page.
			const artefactsService = new ItemsService('artefacts', {
				schema: req.schema,
				accountability: null,
			});

            // Fields shown on the page; also used to read the parent artefact for inherited metadata.
			const artefactFields = [
				'id', 'title', 'published', 'gltf_file', 'obj_file', 'ThreeD_model_id', 'robot_scan_id',
				'obj_files.directus_files_id', // e.g., ["ben-uuid", "ben_ks-uuid"]
				// Heritage Asset
				'description', 'date_timespan', 'dimensions', 'owner', 'textile_category',
				'keywords', 'inventory_number', 'origin',
				// Digital Asset
				'digitization_methods', 'digitization_actor', 'resolution',
				// 1. Conservation — Identification
				'accession_number', 'reference_name_number', 'material_analyzed',
				// 1. Conservation — Condition
				'object_status', 'condition_assessment', 'state_of_preservation', 'type_of_preservation',
				// 1. Conservation — Preventive conservation
				'temperature', 'humidity', 'type_of_container', 'mount', 'result',
				// 1. Conservation — Interventive conservation
				'yes_no', 'conservation_date', 'cleaning', 'introduction_of_foreign_material', 'specific_foreign_material_introduce',
				// 2. Analysis — Identification
				'material_analyzed_analysis',
				// 2. Analysis — Non-destructive analysis
				'method_of_analysis', 'type_of_instrument', 'aim', 'result_analysis',
				// 2. Analysis — Destructive analysis
				'sample_material', 'area_of_sample_on_object', 'size_of_samples', 'sample_weight', 'method_of_destructive_analysis', 'type_of_destructive_instrument', 'aim_destructive', 'result_destructive',
				// 3. Documentation — Identification
				'current_location_doc', 'external_link_doc', 'origin_doc','location_doc', 'provenance_doc',
				'belongs_to_a_group_doc', 'belongs_to_a_subgroup', 'documented_by', 'date_of_upload_doc',
				'type_of_object_doc', 'specific_type_of_object', 'maximum_dimensions_doc', 'date_period_doc', 'publication_doc',
				// 3. Documentation — Technological analysis — Primary structure
				'material_pr_structure', 'type_of_weave_pr_structure', 'type_of_weave_specification_pr_structure', 'weave_count_pr_structure',
				'thread_diameter_pr_structure', 'thread_ply_pr_structure', 'thread_twist_pr_structure', 'twist_angle_pr_structure', 'twist_method_pr_structure',
				'thread_diameter_pr_structure_b', 'thread_ply_pr_structure_b', 'thread_twist_pr_structure_b', 'twist_angle_pr_structure_b', 'twist_method_pr_structure_b',
				// 3. Documentation — Technological analysis — Decoration
				'type_of_decoration', 'decorations_specifics', 'decoration_material', 'decoration_thread_diameter', 'decoration_thread_specific',
				// Legacy fields
				'creator', 'sensor', 'location', 'source', 'time_period', 'collection', 'use_case'
			];

            // Fetches artefact from database by ID
			const artefacts = await artefactsService.readByQuery({
				fields: artefactFields,
				filter: { id: { _eq: req.params.id } },
				limit: 1
			});

			if (!artefacts || artefacts.length === 0) {
				return res.status(404).send('Artefact not found');
			}

			const artefact = artefacts[0];

			// Non-admins cannot access unpublished artefacts.
			if (!isAdmin && !artefact.published) {
				return res.status(404).send('Artefact not found');
			}

			// Fetch all robot images from the same scan as the linked image_id.
			// Step 1: get scan_id from image_id. Step 2: get all images in that scan.
			let robotImages = [];
			let robotImagesError = null;
			if (artefact.robot_scan_id && database) {
				try {
					const ref = await database('robot_images')
						.where('image_id', artefact.robot_scan_id)
						.select('scan_id')
						.first();
					if (ref) {
						robotImages = await database('robot_images')
							.where('scan_id', ref.scan_id)
							.orderBy('timestamp', 'asc');
					}
				} catch (err) {
					console.error('Failed to fetch robot images:', err.message);
					robotImagesError = err.message;
				}
			}

			// Parent/child artefacts are linked through the child's 'parent_object_id' field:
			// children = artefacts whose parent_object_id is this artefact; parent = this artefact's parent_object_id.
			// Non-admins only see published ones. select('*') keeps the page working where the field does not exist yet.
			let childArtefacts = [];
			let parentArtefact = null;
			if (database) {
				try {
					const children = await database('artefacts')
						.where('parent_object_id', artefact.id)
						.whereNot('id', artefact.id)
						.select('*')
						.orderBy('id', 'asc');
					childArtefacts = children
						.filter(a => isAdmin || a.published)
						.map(a => ({ id: a.id, title: a.title }));

					const own = await database('artefacts').where('id', artefact.id).select('*').first();
					if (own?.parent_object_id && String(own.parent_object_id) !== String(artefact.id)) {
						// Read through Directus with the same fields, so values are formatted like the child's.
						const [parent] = await artefactsService.readByQuery({
							fields: artefactFields,
							filter: { id: { _eq: own.parent_object_id } },
							limit: 1
						});
						if (parent && (isAdmin || parent.published)) {
							parentArtefact = parent;
						}
					}
				} catch (err) {
					console.error('Failed to fetch parent/child artefacts:', err.message);
				}
			}

			// Metadata inheritance: a child's empty field takes its parent's value. Identity and
			// 3D/asset fields always stay the child's own. inheritedFields marks values as "(from parent)".
			const notInherited = new Set([
				'id', 'title', 'published', 'gltf_file', 'obj_file', 'obj_files', 'ThreeD_model_id', 'robot_scan_id', 'thumbnail'
			]);
			const isEmpty = value => value === null || value === undefined
				|| (typeof value === 'string' && value.trim() === '')
				|| (Array.isArray(value) && value.length === 0);
			const inheritedFields = new Set();
			if (parentArtefact) {
				for (const field of Object.keys(artefact)) {
					if (!notInherited.has(field) && isEmpty(artefact[field]) && !isEmpty(parentArtefact[field])) {
						artefact[field] = parentArtefact[field];
						inheritedFields.add(field);
					}
				}
			}
			const fromParent = field => inheritedFields.has(field)
				? ' <small class="text-muted fst-italic">(from parent)</small>'
				: '';

			// Use case for the breadcrumb: the artefact's own use_case number ("1"), else its parent's,
			// matched to the Collections use case; shown by name only ("Greek Ancient Textiles").
			const useCaseNumber = String(artefact.use_case || parentArtefact?.use_case || '').match(/\d+/)?.[0];
			const useCase = useCaseNumber && USE_CASES.find(uc => uc.key.startsWith(`${useCaseNumber}.`));
			const useCaseName = useCase ? useCase.label.replace(/^\d+\.\s*/, '') : '';

			// Build asset URL — prefer a linked reconstruction GLB, then fall back to uploaded files
			let modelUrl = '';
			if (artefact.ThreeD_model_id) {
				modelUrl = `/archive/assets/reconstruction/${artefact.ThreeD_model_id}/model`;
			} else if (artefact.gltf_file) {
				modelUrl = `/archive/assets/${artefact.gltf_file}`;
			} else if (artefact.obj_file) {
				// Extract file IDs from obj_files relational field
				const relatedFileIds = artefact.obj_files?.map(f => f.directus_files_id).filter(Boolean) || []; // e.g., ["ben-uuid","ben_ks-uuid"]
				if (relatedFileIds.length > 0) {
					modelUrl = `/archive/assets/${artefact.obj_file}?obj_files=${relatedFileIds.join(',')}`; // Result: "/assets/ben-uuid?obj_files=ben-uuid,ben_ks-uuid"
				} else {
					modelUrl = `/archive/assets/${artefact.obj_file}`;
				}
			}

			const content = `
${renderNavbar('collections', true)}

<div class="container mb-5">
    <div class="row mt-3">
        <div class="col-0 col-lg-2"></div>
        <div class="col-12 col-lg-10">
            <nav aria-label="breadcrumb">
                <ol class="breadcrumb">
                    <li class="breadcrumb-item"><a href="/archive">Home</a></li>
                    <li class="breadcrumb-item"><a href="/archive/collections">Collections</a></li>
                    ${useCaseName ? `<li class="breadcrumb-item"><a href="/archive/collections/use-case-${useCaseNumber}">${useCaseName}</a></li>` : ''}
                    ${parentArtefact ? `<li class="breadcrumb-item"><a href="/archive/artefacts/${parentArtefact.id}">${parentArtefact.title || `Artefact ${parentArtefact.id}`}</a></li>` : ''}
                    <li class="breadcrumb-item active" aria-current="page">${artefact.title || 'Artefact'}</li>
                </ol>
            </nav>
        </div>
    </div>

    <div class="row mt-3">
        <div class="col-0 col-lg-2"></div>
        <div class="col-12 col-lg-8">
            ${modelUrl ? `
            <div class="mt-3 mb-4">
                <div id="artefact-model" style="height: 555px;">
                   <model-viewer
                     src="${modelUrl}"
                     camera-controls
                     auto-rotate
                     environment-image="legacy"
                     exposure="1.2"
                     shadow-intensity="0.5"
                     tone-mapping="commerce"
                     style="width:100%; height:100%;">
                   </model-viewer>
                </div>
            </div>

            <script>
                /**
                 * Annotate with THOTH - Main function
                 *
                 * This function:
                 * 1. Shows loading spinner on button
                 * 2. Calls API endpoint to get or create ATON scene
                 * 3. Opens THOTH annotator in new tab with the scene
                 */
                async function annotateWithThoth(artefactId) {
                    const btn = event.target.closest('button');
                    const originalText = btn.innerHTML;
                    btn.disabled = true;
                    btn.innerHTML = '<i class="fas fa-spinner fa-spin"></i> Preparing scene...';

                    try {
                        // Call endpoint that gets existing scene or creates new one
                        const response = await fetch('/archive/aton/scene/' + artefactId + '/url');
                        const data = await response.json();

                        if (data.success) {
                            console.log('Scene data:', data);
                            // Open THOTH with the scene
                            window.open(data.sceneUrl, '_blank');
                        } else {
                            alert('Error: ' + (data.message || 'Failed to prepare scene'));
                        }
                    } catch (error) {
                        alert('Error: ' + error.message);
                    } finally {
                        btn.disabled = false;
                        btn.innerHTML = originalText;
                    }
                }
            </script>
            ` : robotImages.length > 0 ? `
            <div class="mt-3 mb-4">
                <!-- <h5 class="mb-3">Robot Scan Images</h5> -->
                ${robotImagesError ? `<p class="text-danger small mt-2">DB error: ${robotImagesError}</p>` : ''}
                <div class="row g-2">
                    ${robotImages.map(img => {
                        const encodedFilename = encodeURIComponent(img.filename);
                        const url = `/archive/assets/robot-image/${img.scan_id}/${encodedFilename}`;
                        return `
                    <div class="col-6 col-md-3 col-lg-2">
                        <a href="${url}" target="_blank">
                            <img
                                src="${url}"
                                alt="${img.filename}"
                                class="img-fluid rounded"
                                style="width:100%; height:120px; object-fit:cover;"
                                loading="lazy">
                        </a>
                    </div>`;
                    }).join('\n')}
                </div>
            </div>
            ` : ''}

            ${modelUrl || parentArtefact || childArtefacts.length > 0 ? `
            <!-- Action buttons: shown for every artefact; THOTH only when there is a 3D model -->
            <div class="row mt-4">
                <div class="col-12 mb-3 d-flex justify-content-end gap-2">
                    ${parentArtefact ? `
                    <!-- Text link styled like "← Back to Collections", pushed to the left of the buttons -->
                    <a href="/archive/artefacts/${parentArtefact.id}" class="me-auto align-self-center" title="${parentArtefact.title || `Artefact ${parentArtefact.id}`}">← Return to Parent Artefact</a>
                    ` : ''}
                    ${modelUrl ? `
                    <button onclick="window.open('https://thoth.textailes.athenarc.gr/a/thoth/?scene_id=artefact_${artefact.id}&artefact_id=${artefact.id}', '_blank')" class="btn btn-red">
                        <i class="fas fa-edit"></i> Annotate with THOTH
                    </button>
                    ` : ''}
                    ${childArtefacts.length > 0 ? `
                    <div class="dropdown">
                        <button class="btn btn-red-soft dropdown-toggle" type="button" id="childArtefactsDropdown" data-bs-toggle="dropdown" aria-expanded="false">
                            <i class="fas fa-link"></i> View Child Artefacts (${childArtefacts.length})
                        </button>
                        <ul class="dropdown-menu dropdown-menu-end dropdown-menu-red" aria-labelledby="childArtefactsDropdown">
                            ${childArtefacts.map(child => `
                            <li><a class="dropdown-item" href="/archive/artefacts/${child.id}">${child.title || `Artefact ${child.id}`}</a></li>`).join('')}
                        </ul>
                    </div>
                    ` : ''}
                </div>
            </div>
            ` : ''}

            <div class="row mt-4">
                <!-- Heritage Asset Section -->
                <div class="col-12 mb-4">
                    <h4 class="border-bottom pb-2">Heritage Asset</h4>
                    <div class="row">
                        <div class="col-md-6">
                            <dl>
                                <dt class="samewidth">Title:</dt>
                                <dd>${artefact.title || 'N/A'}${fromParent('title')}</dd>
                                
                                <dt class="samewidth">Description:</dt>
                                <dd>${artefact.description || 'N/A'}${fromParent('description')}</dd>
                                
                                <dt class="samewidth">Date - Timespan:</dt>
                                <dd>${artefact.date_timespan || 'N/A'}${fromParent('date_timespan')}</dd>

                                <dt class="samewidth">Dimensions:</dt>
                                <dd>${artefact.dimensions || 'N/A'}${fromParent('dimensions')}</dd>

                                <dt class="samewidth">Heritage Asset Owner:</dt>
                                <dd>${artefact.owner || 'N/A'}${fromParent('owner')}</dd>

                                <dt class="samewidth">Category of Textile:</dt>
                                <dd>${artefact.textile_category || 'N/A'}${fromParent('textile_category')}</dd>

                                <dt class="samewidth">Keywords:</dt>
                                <dd>${artefact.keywords || 'N/A'}${fromParent('keywords')}</dd>

                                <dt class="samewidth">Inventory Number:</dt>
                                <dd>${artefact.inventory_number || 'N/A'}${fromParent('inventory_number')}</dd>

                                <dt class="samewidth">Origin:</dt>
                                <dd>${artefact.origin || 'N/A'}${fromParent('origin')}</dd>
                            </dl>
                        </div>
                    </div>
                </div>

                <!-- Digital Asset Section -->
                <div class="col-12 mb-4">
                    <h4 class="border-bottom pb-2">Digital Asset</h4>
                    <div class="row">
                        <div class="col-md-6">
                            <dl>
                                <dt class="samewidth">Digitization methods:</dt>
                                <dd>${artefact.digitization_methods || 'N/A'}${fromParent('digitization_methods')}</dd>
                                
                                <dt class="samewidth">Digitization Actor:</dt>
                                <dd>${artefact.digitization_actor || 'N/A'}${fromParent('digitization_actor')}</dd>
                                
                                <dt class="samewidth">Resolution:</dt>
                                <dd>${artefact.resolution || 'N/A'}${fromParent('resolution')}</dd>
                            </dl>
                        </div>
                    </div>
                </div>

                <!-- Additional Information (toggle only) -->
                <div class="col-12 mb-4">
                    <div class="d-flex align-items-center justify-content-end border-bottom pb-2"
                        role="button"
                        data-bs-toggle="collapse"
                        data-bs-target="#additionalInfoCollapse"
                        aria-expanded="false"
                        aria-controls="additionalInfoCollapse">
                    <div class="d-flex align-items-center">
                        <h4 class="mb-0 fs-6"><em>Additional Information</em></h4>
                        <i class="fas fa-chevron-down ms-1 rotate-on-open"></i>
                    </div>
                </div>

                <!-- Collapsible content (everything hidden until click) -->
                <div class="collapse mt-3" id="additionalInfoCollapse">

                <!-- =========================================================
                     CONSERVATION
                     ========================================================= -->
                <div class="col-12 mb-4">
                    <h2 class="border-bottom pb-2 mt-2 fw-bold text-uppercase">CONSERVATION</h2>

                    <!-- Identification -->
                    <h5 class="mt-4">Identification</h5>
                    <div class="row">
                        <div class="col-md-6">
                            <dl>
                                <dt class="samewidth">Title:</dt>
                                <dd>${artefact.title || 'N/A'}${fromParent('title')}</dd>

                                <dt class="samewidth">ID:</dt>
                                <dd>${artefact.id || 'N/A'}${fromParent('id')}</dd>

                                <dt class="samewidth">Accession Number:</dt>
                                <dd>${artefact.accession_number || 'N/A'}${fromParent('accession_number')}</dd>
                            </dl>
                        </div>
                        <div class="col-md-6">
                            <dl>
                                <dt class="samewidth">Reference Name/Number:</dt>
                                <dd>${artefact.reference_name_number || 'N/A'}${fromParent('reference_name_number')}</dd>

                                <dt class="samewidth">Material Analyzed:</dt>
                                <dd>${artefact.material_analyzed || 'N/A'}${fromParent('material_analyzed')}</dd>
                            </dl>
                        </div>
                    </div>

                    <!-- Condition -->
                    <h5 class="mt-4">Condition</h5>
                    <div class="row">
                        <div class="col-md-6">
                            <dl>
                                <dt class="samewidth">Object Status:</dt>
                                <dd>${artefact.object_status || 'N/A'}${fromParent('object_status')}</dd>

                                <dt class="samewidth">Condition Assessment:</dt>
                                <dd>${artefact.condition_assessment || 'N/A'}${fromParent('condition_assessment')}</dd>
                            </dl>
                        </div>
                        <div class="col-md-6">
                            <dl>
                                <dt class="samewidth">State of Preservation:</dt>
                                <dd>${artefact.state_of_preservation || 'N/A'}${fromParent('state_of_preservation')}</dd>

                                <dt class="samewidth">Type of Preservation:</dt>
                                <dd>${artefact.type_of_preservation || 'N/A'}${fromParent('type_of_preservation')}</dd>
                            </dl>
                        </div>
                    </div>

                    <!-- Preventive Conservation -->
                    <h5 class="mt-4">Preventive Conservation</h5>
                    <div class="row">
                        <div class="col-md-6">
                            <dl>
                                <dt class="samewidth">Temperature:</dt>
                                <dd>${artefact.temperature ? artefact.temperature + '°C' : 'N/A'}${fromParent('temperature')}</dd>

                                <dt class="samewidth">Humidity:</dt>
                                <dd>${artefact.humidity ? artefact.humidity + '% RH' : 'N/A'}${fromParent('humidity')}</dd>

                                <dt class="samewidth">Type of Container:</dt>
                                <dd>${artefact.type_of_container || 'N/A'}${fromParent('type_of_container')}</dd>
                            </dl>
                        </div>
                        <div class="col-md-6">
                            <dl>
                                <dt class="samewidth">Mount:</dt>
                                <dd>${artefact.mount || 'N/A'}${fromParent('mount')}</dd>

                                <dt class="samewidth">Result:</dt>
                                <dd>${artefact.result ? `<a href="${artefact.result}" target="_blank">View</a>` : 'N/A'}${fromParent('result')}</dd>
                            </dl>
                        </div>
                    </div>

                    <!-- Interventive Conservation -->
                    <h5 class="mt-4">Interventive Conservation</h5>
                    <div class="row">
                        <div class="col-md-6">
                            <dl>
                                <dt class="samewidth">Interventive Conservation:</dt>
                                <dd>${artefact.yes_no || 'N/A'}${fromParent('yes_no')}</dd>

                                <dt class="samewidth">Conservation Date:</dt>
                                <dd>${artefact.conservation_date || 'N/A'}${fromParent('conservation_date')}</dd>

                                <dt class="samewidth">Cleaning:</dt>
                                <dd>${artefact.cleaning === true ? 'Yes' : artefact.cleaning === false ? 'No' : 'N/A'}${fromParent('cleaning')}</dd>
                            </dl>
                        </div>
                        <div class="col-md-6">
                            <dl>
                                <dt class="samewidth">Foreign Material Introduced:</dt>
                                <dd>${artefact.introduction_of_foreign_material || 'N/A'}${fromParent('introduction_of_foreign_material')}</dd>

                                <dt class="samewidth">Specific Foreign Material:</dt>
                                <dd>${artefact.specific_foreign_material_introduce || 'N/A'}${fromParent('specific_foreign_material_introduce')}</dd>
                            </dl>
                        </div>
                    </div>
                </div>

                <!-- =========================================================
                     ANALYSIS
                     ========================================================= -->
                <div class="col-12 mb-4">
                    <h2 class="border-bottom pb-2 mt-2 fw-bold text-uppercase">ANALYSIS</h2>

                    <!-- Identification -->
                    <h5 class="mt-4">Identification</h5>
                    <div class="row">
                        <div class="col-md-6">
                            <dl>
                                <dt class="samewidth">Accession Number:</dt>
                                <dd>${artefact.accession_number || 'N/A'}${fromParent('accession_number')}</dd>

                                <dt class="samewidth">Reference Name/Number:</dt>
                                <dd>${artefact.reference_name_number || 'N/A'}${fromParent('reference_name_number')}</dd>
                            </dl>
                        </div>
                        <div class="col-md-6">
                            <dl>
                                <dt class="samewidth">Material Analyzed:</dt>
                                <dd>${artefact.material_analyzed_analysis || 'N/A'}${fromParent('material_analyzed_analysis')}</dd>
                            </dl>
                        </div>
                    </div>

                    <!-- Non-destructive Analysis -->
                    <h5 class="mt-4">Non-destructive Analysis</h5>
                    <div class="row">
                        <div class="col-md-6">
                            <dl>
                                <dt class="samewidth">Method of Analysis:</dt>
                                <dd>${artefact.method_of_analysis || 'N/A'}${fromParent('method_of_analysis')}</dd>

                                <dt class="samewidth">Type of Instrument:</dt>
                                <dd>${artefact.type_of_instrument || 'N/A'}${fromParent('type_of_instrument')}</dd>
                            </dl>
                        </div>
                        <div class="col-md-6">
                            <dl>
                                <dt class="samewidth">Aim:</dt>
                                <dd>${artefact.aim || 'N/A'}${fromParent('aim')}</dd>

                                <dt class="samewidth">Result:</dt>
                                <dd>${artefact.result_analysis ? `<a href="${artefact.result_analysis}" target="_blank">View</a>` : 'N/A'}${fromParent('result_analysis')}</dd>
                            </dl>
                        </div>
                    </div>

                    <!-- Destructive Analysis -->
                    <h5 class="mt-4">Destructive Analysis</h5>
                    <div class="row">
                        <div class="col-md-6">
                            <dl>
                                <dt class="samewidth">Sample Material:</dt>
                                <dd>${artefact.sample_material || 'N/A'}${fromParent('sample_material')}</dd>

                                <dt class="samewidth">Area of Sample on Object:</dt>
                                <dd>${artefact.area_of_sample_on_object || 'N/A'}${fromParent('area_of_sample_on_object')}</dd>

                                <dt class="samewidth">Size of Samples:</dt>
                                <dd>${artefact.size_of_samples || 'N/A'}${fromParent('size_of_samples')}</dd>

                                <dt class="samewidth">Sample Weight:</dt>
                                <dd>${artefact.sample_weight || 'N/A'}${fromParent('sample_weight')}</dd>
                            </dl>
                        </div>
                        <div class="col-md-6">
                            <dl>
                                <dt class="samewidth">Method of Analysis:</dt>
                                <dd>${artefact.method_of_destructive_analysis || 'N/A'}${fromParent('method_of_destructive_analysis')}</dd>

                                <dt class="samewidth">Type of Instrument:</dt>
                                <dd>${artefact.type_of_destructive_instrument || 'N/A'}${fromParent('type_of_destructive_instrument')}</dd>

                                <dt class="samewidth">Aim:</dt>
                                <dd>${artefact.aim_destructive || 'N/A'}${fromParent('aim_destructive')}</dd>

                                <dt class="samewidth">Result:</dt>
                                <dd>${artefact.result_destructive ? `<a href="${artefact.result_destructive}" target="_blank">View</a>` : 'N/A'}${fromParent('result_destructive')}</dd>
                            </dl>
                        </div>
                    </div>
                </div>

                <!-- =========================================================
                     DOCUMENTATION
                     ========================================================= -->
                <div class="col-12 mb-4">
                    <h2 class="border-bottom pb-2 mt-2 fw-bold text-uppercase">DOCUMENTATION</h2>

                    <!-- Identification -->
                    <h5 class="mt-4">Identification</h5>
                    <div class="row">
                        <div class="col-md-6">
                            <dl>
                                <dt class="samewidth">Accession Number:</dt>
                                <dd>${artefact.accession_number || 'N/A'}${fromParent('accession_number')}</dd>

                                <dt class="samewidth">Reference Name/Number:</dt>
                                <dd>${artefact.reference_name_number || 'N/A'}${fromParent('reference_name_number')}</dd>

                                <dt class="samewidth">Current Location:</dt>
                                <dd>${artefact.current_location_doc || 'N/A'}${fromParent('current_location_doc')}</dd>

                                <dt class="samewidth">External Link:</dt>
                                <dd>${artefact.external_link_doc ? `<a href="${artefact.external_link_doc}" target="_blank">${artefact.external_link_doc}</a>` : 'N/A'}${fromParent('external_link_doc')}</dd>

                                <dt class="samewidth">Origin:</dt>
                                <dd>${artefact.origin_doc || 'N/A'}${fromParent('origin_doc')}</dd>

                                <dt class="samewidth">Location:</dt>
                                <dd>${artefact.location_doc || 'N/A'}${fromParent('location_doc')}</dd>

                                <dt class="samewidth">Provenance:</dt>
                                <dd>${artefact.provenance_doc || 'N/A'}${fromParent('provenance_doc')}</dd>

                                <dt class="samewidth">Group:</dt>
                                <dd>${artefact.belongs_to_a_group_doc || 'N/A'}${fromParent('belongs_to_a_group_doc')}</dd>
                            </dl>
                        </div>
                        <div class="col-md-6">
                            <dl>
                                <dt class="samewidth">Subgroup:</dt>
                                <dd>${artefact.belongs_to_a_subgroup || 'N/A'}${fromParent('belongs_to_a_subgroup')}</dd>

                                <dt class="samewidth">Documented By:</dt>
                                <dd>${artefact.documented_by || 'N/A'}${fromParent('documented_by')}</dd>

                                <dt class="samewidth">Date of Upload:</dt>
                                <dd>${artefact.date_of_upload_doc || 'N/A'}${fromParent('date_of_upload_doc')}</dd>

                                <dt class="samewidth">Type of Object:</dt>
                                <dd>${artefact.type_of_object_doc || 'N/A'}${fromParent('type_of_object_doc')}</dd>

                                <dt class="samewidth">Specific Type of Object:</dt>
                                <dd>${artefact.specific_type_of_object || 'N/A'}${fromParent('specific_type_of_object')}</dd>

                                <dt class="samewidth">Maximum Dimensions:</dt>
                                <dd>${artefact.maximum_dimensions_doc || 'N/A'}${fromParent('maximum_dimensions_doc')}</dd>

                                <dt class="samewidth">Date - Period:</dt>
                                <dd>${artefact.date_period_doc || 'N/A'}${fromParent('date_period_doc')}</dd>
                            </dl>
                        </div>
                    </div>
                    <div class="row">
                        <div class="col-12">
                            <dl>
                                <dt class="samewidth">Publication:</dt>
                                <dd style="white-space: pre-wrap;">${artefact.publication_doc || 'N/A'}${fromParent('publication_doc')}</dd>
                            </dl>
                        </div>
                    </div>

                    <!-- Technological Analysis -->
                    <h5 class="mt-4">Technological Analysis</h5>

                    <!-- Primary Structure -->
                    <h6 class="mt-3 ms-3"><em>Primary Structure</em></h6>
                    <div class="row ms-1">
                        <div class="col-md-6">
                            <dl>
                                <dt class="samewidth">Material:</dt>
                                <dd>${artefact.material_pr_structure || 'N/A'}${fromParent('material_pr_structure')}</dd>

                                <dt class="samewidth">Type of Weave:</dt>
                                <dd>${artefact.type_of_weave_pr_structure || 'N/A'}${fromParent('type_of_weave_pr_structure')}</dd>

                                <dt class="samewidth">Type of Weave Specification:</dt>
                                <dd>${artefact.type_of_weave_specification_pr_structure || 'N/A'}${fromParent('type_of_weave_specification_pr_structure')}</dd>

                                <dt class="samewidth">Weave Count:</dt>
                                <dd>${artefact.weave_count_pr_structure || 'N/A'}${fromParent('weave_count_pr_structure')}</dd>
                            </dl>
                            <p class="mb-1"><strong>Thread A</strong></p>
                            <dl>
                                <dt class="samewidth">Diameter:</dt>
                                <dd>${artefact.thread_diameter_pr_structure || 'N/A'}${fromParent('thread_diameter_pr_structure')}</dd>

                                <dt class="samewidth">Ply:</dt>
                                <dd>${artefact.thread_ply_pr_structure || 'N/A'}${fromParent('thread_ply_pr_structure')}</dd>

                                <dt class="samewidth">Twist:</dt>
                                <dd>${artefact.thread_twist_pr_structure || 'N/A'}${fromParent('thread_twist_pr_structure')}</dd>

                                <dt class="samewidth">Twist Angle:</dt>
                                <dd>${artefact.twist_angle_pr_structure || 'N/A'}${fromParent('twist_angle_pr_structure')}</dd>

                                <dt class="samewidth">Twist Method:</dt>
                                <dd>${artefact.twist_method_pr_structure || 'N/A'}${fromParent('twist_method_pr_structure')}</dd>
                            </dl>
                        </div>
                        <div class="col-md-6">
                            <p class="mb-1"><strong>Thread B</strong></p>
                            <dl>
                                <dt class="samewidth">Diameter:</dt>
                                <dd>${artefact.thread_diameter_pr_structure_b || 'N/A'}${fromParent('thread_diameter_pr_structure_b')}</dd>

                                <dt class="samewidth">Ply:</dt>
                                <dd>${artefact.thread_ply_pr_structure_b || 'N/A'}${fromParent('thread_ply_pr_structure_b')}</dd>

                                <dt class="samewidth">Twist:</dt>
                                <dd>${artefact.thread_twist_pr_structure_b || 'N/A'}${fromParent('thread_twist_pr_structure_b')}</dd>

                                <dt class="samewidth">Twist Angle:</dt>
                                <dd>${artefact.twist_angle_pr_structure_b || 'N/A'}${fromParent('twist_angle_pr_structure_b')}</dd>

                                <dt class="samewidth">Twist Method:</dt>
                                <dd>${artefact.twist_method_pr_structure_b || 'N/A'}${fromParent('twist_method_pr_structure_b')}</dd>
                            </dl>
                        </div>
                    </div>

                    <!-- Decoration -->
                    <h6 class="mt-3 ms-3"><em>Decoration</em></h6>
                    <div class="row ms-1">
                        <div class="col-md-6">
                            <dl>
                                <dt class="samewidth">Type of Decoration:</dt>
                                <dd>${artefact.type_of_decoration || 'N/A'}${fromParent('type_of_decoration')}</dd>

                                <dt class="samewidth">Decoration Specifics:</dt>
                                <dd>${artefact.decorations_specifics || 'N/A'}${fromParent('decorations_specifics')}</dd>

                                <dt class="samewidth">Decoration Material:</dt>
                                <dd>${artefact.decoration_material || 'N/A'}${fromParent('decoration_material')}</dd>
                            </dl>
                        </div>
                        <div class="col-md-6">
                            <dl>
                                <dt class="samewidth">Decoration Thread Diameter:</dt>
                                <dd>${artefact.decoration_thread_diameter || 'N/A'}${fromParent('decoration_thread_diameter')}</dd>

                                <dt class="samewidth">Decoration Thread Specific:</dt>
                                <dd>${artefact.decoration_thread_specific || 'N/A'}${fromParent('decoration_thread_specific')}</dd>
                            </dl>
                        </div>
                    </div>
                </div>

                <!-- Legacy Additional Information -->
                <div class="col-12 mb-4">
                    <h4 class="border-bottom pb-2">Additional Information</h4>
                    <div class="row">
                        <div class="col-md-6">
                            <dl>
                                <dt class="samewidth">Use Case:</dt>
                                <dd>${artefact.use_case || 'N/A'}${fromParent('use_case')}</dd>

                                <dt class="samewidth">Collection:</dt>
                                <dd>${artefact.collection || 'N/A'}${fromParent('collection')}</dd>

                                <dt class="samewidth">Time Period:</dt>
                                <dd>${artefact.time_period || 'N/A'}${fromParent('time_period')}</dd>
                            </dl>
                        </div>
                        <div class="col-md-6">
                            <dl>
                                <dt class="samewidth">Creator:</dt>
                                <dd>${artefact.creator || 'N/A'}${fromParent('creator')}</dd>

                                <dt class="samewidth">Sensor:</dt>
                                <dd>${artefact.sensor || 'N/A'}${fromParent('sensor')}</dd>

                                <dt class="samewidth">Location:</dt>
                                <dd>${artefact.location || 'N/A'}${fromParent('location')}</dd>
                            </dl>
                        </div>
                    </div>
                </div>
            </div>
            
            <p class="mt-3"><a href="/archive/collections">← Back to Collections</a></p>
        </div>
        <div class="col-0 col-lg-2"></div>
    </div>
</div>

${renderFooter()}`;

			const html = renderHtmlPage({
				title: `${artefact.title || 'Artefact'} - Digital TEXTaiLES Archive`,
				content,
				includeModelViewer: true,
				bodyClass: 'id="artefact" tabindex="0"',
				cspPolicy: CSP_POLICY
			});
			res.send(html);
		} catch (error) {
			console.error('Artefact view error:', error);
			res.status(500).send('Error: ' + error.message);
		}
	});
};
