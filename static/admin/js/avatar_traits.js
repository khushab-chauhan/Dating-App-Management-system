// static/admin/js/avatar_traits.js
document.addEventListener("DOMContentLoaded", function() {
    console.log("Avatar traits filtering initialized");

    // Function to extract both Group ID and Option ID from the p tag text
    function extractIdsFromPTag(formIndex) {
        // Look for the p tag that contains the ID information
        const formContainer = document.querySelector(`#avatartraitoption_set-${formIndex}`);
        if (!formContainer) return { groupId: null, optionId: null };
        
        // Find the p tag that contains the ID pattern
        const pTags = formContainer.querySelectorAll('p');
        for (const p of pTags) {
            const text = p.textContent.trim();
            console.log(`Checking p tag text for form ${formIndex}:`, text);
            
            // Look for pattern like "Group ID :- 201 - Age , Option ID :- 2001 - 18-22: Fresh & Fun"
            const groupMatch = text.match(/Group ID\s*:-?\s*(\d+)/i);
            const optionMatch = text.match(/Option ID\s*:-?\s*(\d+)/i);
            
            if (groupMatch || optionMatch) {
                const groupId = groupMatch ? groupMatch[1] : null;
                const optionId = optionMatch ? optionMatch[1] : null;
                
                console.log(`Extracted from form ${formIndex} - Group ID: ${groupId}, Option ID: ${optionId}`);
                return { groupId, optionId };
            }
        }
        
        console.log(`No IDs found in form ${formIndex}`);
        return { groupId: null, optionId: null };
    }

    // Function to set selected option by ID
    function setSelectedOptionById(selectElement, targetId, selectType = '') {
        if (!selectElement || !targetId) return false;
        
        const targetIdStr = String(targetId);
        console.log(`Looking for ${selectType} option with value ${targetIdStr}`);
        
        // Find and select the option with matching value
        const options = Array.from(selectElement.options);
        const matchingOption = options.find(option => String(option.value) === targetIdStr);
        
        if (matchingOption) {
            selectElement.value = targetIdStr;
            // Trigger change event to update validation
            selectElement.dispatchEvent(new Event('change', { bubbles: true }));
            console.log(`Selected ${selectType} option with ID ${targetIdStr}: ${matchingOption.text}`);
            return true;
        } else {
            console.log(`${selectType} option with ID ${targetIdStr} not found. Available options:`, 
                options.map(opt => `${opt.value}: ${opt.text}`));
            return false;
        }
    }

    // Function to clear validation errors for a specific form
    function clearValidationErrors(formIndex) {
        const formContainer = document.querySelector(`#avatartraitoption_set-${formIndex}`);
        if (formContainer) {
            // Remove error classes and messages
            const errorElements = formContainer.querySelectorAll('.error, .errorlist');
            errorElements.forEach(element => {
                element.remove();
            });
            
            // Remove error styling from form fields
            const fieldElements = formContainer.querySelectorAll('.form-row');
            fieldElements.forEach(element => {
                element.classList.remove('errors');
            });
            
            console.log(`Cleared validation errors for form ${formIndex}`);
        }
    }

    // Function to get all selected trait groups across all forms
    function getSelectedTraitGroups() {
        const selectedGroups = new Set();
        let formIndex = 0;
        let found = true;

        while (found) {
            const traitGroupSelect = document.getElementById(`id_avatartraitoption_set-${formIndex}-trait_group`);
            if (traitGroupSelect && traitGroupSelect.value) {
                selectedGroups.add(traitGroupSelect.value);
                formIndex++;
            } else if (traitGroupSelect) {
                formIndex++;
            } else {
                found = false;
            }
        }

        return selectedGroups;
    }

    // Function to update trait group options visibility across all forms
    function updateTraitGroupAvailability() {
        const selectedGroups = getSelectedTraitGroups();
        let formIndex = 0;
        let found = true;

        while (found) {
            const traitGroupSelect = document.getElementById(`id_avatartraitoption_set-${formIndex}-trait_group`);
            if (traitGroupSelect) {
                const currentValue = traitGroupSelect.value;
                
                // Update option visibility
                Array.from(traitGroupSelect.options).forEach(option => {
                    if (option.value && option.value !== currentValue) {
                        if (selectedGroups.has(option.value)) {
                            option.disabled = true;
                            option.style.display = 'none';
                        } else {
                            option.disabled = false;
                            option.style.display = '';
                        }
                    }
                });
                
                formIndex++;
            } else {
                found = false;
            }
        }
    }

    // Function to initialize filtering for a specific inline form
    function initializeInlineForm(formIndex) {
        const personaTypeSelect = document.getElementById("id_persona_type");
        const traitGroupSelect = document.getElementById(`id_avatartraitoption_set-${formIndex}-trait_group`);
        const traitOptionSelect = document.getElementById(`id_avatartraitoption_set-${formIndex}-trait_option`);
        let lastLoadTraitGroup = null;
        let lastLoadTraitOption = null;
        if (!personaTypeSelect || !traitGroupSelect || !traitOptionSelect) {
            console.log(`Form elements not found for index ${formIndex}`);
            return;
        }

        console.log(`Initializing form ${formIndex}`);
        
        // Extract both Group ID and Option ID from the p tag for this form
        const { groupId, optionId } = extractIdsFromPTag(formIndex);
        console.log(`Form ${formIndex} extracted IDs - Group: ${groupId}, Option: ${optionId}`);

        // Load trait groups based on persona type
        async function loadTraitGroups(restoreFromPTag = false) {
            const selectedPersonaType = personaTypeSelect.value;
            console.log(`Loading trait groups for persona type: ${selectedPersonaType}`);
        
            // Store current selection before clearing
            const currentSelection = traitGroupSelect.value;
            
            if (lastLoadTraitGroup === selectedPersonaType){
                console.log("No change in persona type");
                return;
            }
            lastLoadTraitGroup = selectedPersonaType;
            
            // Clear existing options except the first placeholder
            traitGroupSelect.innerHTML = '<option value="">Select trait group...</option>';
            traitOptionSelect.innerHTML = '<option value="">Select trait option...</option>';
        
            if (!selectedPersonaType) return;
        
            // Show loading state
            traitGroupSelect.disabled = true;
            traitOptionSelect.disabled = true;
        
            try {
                const response = await fetch(`/personas/trait-groups/?persona_type=${selectedPersonaType}`);
                const data = await response.json();
        
                console.log(`Loaded ${data.length} trait groups:`, data);
        
                data.forEach(group => {
                    const option = document.createElement('option');
                    // Handle both direct objects and Django serialized format
                    if (group.fields) {
                        // Django serialized format
                        option.value = group.pk;
                        option.text = group.fields.label || group.fields.name;
                    } else {
                        // Direct object format
                        option.value = group.id;
                        option.text = group.label || group.name;
                    }
                    traitGroupSelect.add(option);
                });
        
                traitGroupSelect.disabled = false;
                
                // Try to restore selection in this order:
                // 1. From extracted Group ID (if restoreFromPTag is true)
                // 2. From current selection (if it exists in new options)
                let selectionSet = false;
                
                if (restoreFromPTag && groupId) {
                    selectionSet = setSelectedOptionById(traitGroupSelect, groupId, 'trait group');
                    if (selectionSet) {
                        // Clear validation errors when successfully setting selection
                        clearValidationErrors(formIndex);
                        // Load trait options for the selected group
                        await loadTraitOptions(true);
                    }
                }
                
                if (!selectionSet && currentSelection) {
                    const optionExists = Array.from(traitGroupSelect.options).some(option => 
                        String(option.value) === String(currentSelection)
                    );
                    if (optionExists) {
                        traitGroupSelect.value = currentSelection;
                        // Trigger change event for validation
                        traitGroupSelect.dispatchEvent(new Event('change', { bubbles: true }));
                        console.log(`Restored previous trait group selection: ${currentSelection}`);
                        await loadTraitOptions();
                    }
                }
        
                // Update availability after loading new options
                updateTraitGroupAvailability();
        
            } catch (error) {
                console.error("Error fetching trait groups:", error);
                traitGroupSelect.disabled = false;
                traitGroupSelect.innerHTML = '<option value="">Error loading groups</option>';
            }
        }
        
        // Updated loadTraitOptions function
        async function loadTraitOptions(restoreFromPTag = false) {
            const selectedTraitGroup = traitGroupSelect.value;
            console.log(`Loading trait options for trait group: ${selectedTraitGroup}`);
        
            // Store current selection before clearing
            const currentSelection = traitOptionSelect.value;
        
            // Clear existing options except the first placeholder
            traitOptionSelect.innerHTML = '<option value="">Select trait option...</option>';
        
            if (!selectedTraitGroup) {
                traitOptionSelect.disabled = false;
                return;
            }
            // Store current selection before clearing
            
            if (lastLoadTraitOption === selectedTraitGroup){
                console.log("No change in trait group");
                return;
            }
            lastLoadTraitOption = selectedTraitGroup;
            // Clear existing options except the first placeholder
            // Show loading state
            traitOptionSelect.disabled = true;
        
            try {
                const response = await fetch(`/personas/trait-options/?trait_group=${selectedTraitGroup}`);
                const data = await response.json();
        
                console.log(`Loaded ${data.length} trait options:`, data);
        
                data.forEach(option => {
                    const optionElement = document.createElement('option');
                    // Handle both direct objects and Django serialized format
                    if (option.fields) {
                        // Django serialized format
                        optionElement.value = option.pk;        
                        optionElement.text = option.fields.label;
                    } else {
                        // Direct object format
                        optionElement.value = option.id;
                        optionElement.text = option.label || option.name;
                    }
                    traitOptionSelect.add(optionElement);
                });
        
                traitOptionSelect.disabled = false;
                
                // Try to restore selection in this order:
                // 1. From extracted Option ID (if restoreFromPTag is true)
                // 2. From current selection (if it exists in new options)
                let selectionSet = false;
                
                if (restoreFromPTag && optionId) {
                    selectionSet = setSelectedOptionById(traitOptionSelect, optionId, 'trait option');
                    if (selectionSet) {
                        // Clear validation errors when successfully setting selection
                        clearValidationErrors(formIndex);
                    }
                }
                
                if (!selectionSet && currentSelection) {
                    const optionExists = Array.from(traitOptionSelect.options).some(option => 
                        String(option.value) === String(currentSelection)
                    );
                    if (optionExists) {
                        traitOptionSelect.value = currentSelection;
                        // Trigger change event for validation
                        traitOptionSelect.dispatchEvent(new Event('change', { bubbles: true }));
                        console.log(`Restored previous trait option selection: ${currentSelection}`);
                        selectionSet = true; 
                    }
                }
            if (!selectionSet && optionId){
                setSelectedOptionById(traitOptionSelect, optionId, 'trait option');
            }
        
            } catch (error) {
                console.error("Error fetching trait options:", error);
                traitOptionSelect.disabled = false;
                traitOptionSelect.innerHTML = '<option value="">Error loading options</option>';
            }
        }

        // Event listeners with validation error clearing
        personaTypeSelect.addEventListener("change", () => {
            clearValidationErrors(formIndex);
            loadTraitGroups(false);
        });
        
        traitGroupSelect.addEventListener("change", function() {
            clearValidationErrors(formIndex);
            loadTraitOptions(false);
            updateTraitGroupAvailability();
        });

        traitOptionSelect.addEventListener("change", function() {
            if (this.value) {
                clearValidationErrors(formIndex);
            }
        });

        // Initialize based on current state
        if (personaTypeSelect.value) {
            console.log('Persona type selected, loading with P tag restoration');
            // Load trait groups and try to restore from P tag
            loadTraitGroups(true);
        } else if (groupId || optionId) {
            console.log('No persona type but found IDs in P tag, checking current selections');
            
            // Try to set trait group selection if we have groupId and options exist
            if (groupId && traitGroupSelect.options.length > 1) {
                const groupSet = setSelectedOptionById(traitGroupSelect, groupId, 'trait group');
                if (groupSet) {
                    clearValidationErrors(formIndex);
                    // If group was set, try to load and set trait options
                    loadTraitOptions(true);
                }
            }
            
            // Try to set trait option selection if we have optionId and options exist
            if (optionId && traitOptionSelect.options.length > 1) {
                const optionSet = setSelectedOptionById(traitOptionSelect, optionId, 'trait option');
                if (optionSet) {
                    clearValidationErrors(formIndex);
                }
            }
            
            updateTraitGroupAvailability();
        } else {
            // Update availability for existing values
            setTimeout(() => updateTraitGroupAvailability(), 100);
        }

        // Force validation refresh after initialization
        setTimeout(() => {
            if (traitGroupSelect.value && traitOptionSelect.value) {
                clearValidationErrors(formIndex);
            }
        }, 500);
    }

    // Track which forms have been initialized
    const initializedForms = new Set();

    // Initialize all existing inline forms
    function initializeAllInlineForms() {
        let formIndex = 0;
        let found = true;

        while (found) {
            const traitGroupSelect = document.getElementById(`id_avatartraitoption_set-${formIndex}-trait_group`);
            if (traitGroupSelect) {
                // Only initialize if not already initialized
                if (!initializedForms.has(formIndex)) {
                    initializeInlineForm(formIndex);
                    initializedForms.add(formIndex);
                    // Update availability after initializing new form
                    setTimeout(() => updateTraitGroupAvailability(), 50);
                }
                formIndex++;
            } else {
                found = false;
            }
        }

        console.log(`Checked ${formIndex} inline forms, initialized: ${Array.from(initializedForms)}`);
    }

    // Handle dynamically added inline forms
    function handleDynamicInlines() {
        // Observer to detect new inline forms being added
        const observer = new MutationObserver(function(mutations) {
            mutations.forEach(function(mutation) {
                mutation.addedNodes.forEach(function(node) {
                    if (node.nodeType === Node.ELEMENT_NODE) {
                        // Check if this is a new inline form
                        const traitGroupSelects = node.querySelectorAll('[id*="avatartraitoption_set-"][id*="-trait_group"]');
                        traitGroupSelects.forEach(select => {
                            const match = select.id.match(/avatartraitoption_set-(\d+)-trait_group/);
                            if (match) {
                                const formIndex = parseInt(match[1]);
                                // Only initialize if not already initialized
                                if (!initializedForms.has(formIndex)) {
                                    console.log(`New inline form detected at index: ${formIndex}`);
                                    initializeInlineForm(formIndex);
                                    initializedForms.add(formIndex);
                                }
                            }
                        });
                    }
                });
            });
        });

        // Start observing
        const inlineContainer = document.querySelector('.inline-group');
        if (inlineContainer) {
            observer.observe(inlineContainer, {
                childList: true,
                subtree: true
            });
        }

        // Also handle clicks on "Add another" button
        document.addEventListener('click', function(e) {
            if (e.target.matches('.add-row a') || e.target.closest('.add-row a')) {
                setTimeout(() => {
                    initializeAllInlineForms();
                    updateTraitGroupAvailability();
                }, 100);
            }
        });

        // Handle form deletion - remove from initialized set
        document.addEventListener('click', function(e) {
            if (e.target.matches('.delete-row a') || e.target.closest('.delete-row a')) {
                setTimeout(() => {
                    // Clean up initialized forms set by checking which forms still exist
                    const existingIndices = new Set();
                    let formIndex = 0;
                    let found = true;
                    
                    while (found) {
                        const traitGroupSelect = document.getElementById(`id_avatartraitoption_set-${formIndex}-trait_group`);
                        if (traitGroupSelect) {
                            existingIndices.add(formIndex);
                            formIndex++;
                        } else {
                            found = false;
                        }
                    }
                    
                    // Remove non-existing forms from initialized set
                    for (const index of initializedForms) {
                        if (!existingIndices.has(index)) {
                            initializedForms.delete(index);
                        }
                    }
                    
                    console.log(`After deletion, initialized forms: ${Array.from(initializedForms)}`);
                    updateTraitGroupAvailability();
                }, 100);
            }
        });
    }

    // Force clear all validation errors on page load
    setTimeout(() => {
        let formIndex = 0;
        let found = true;
        while (found) {
            const formContainer = document.querySelector(`#avatartraitoption_set-${formIndex}`);
            if (formContainer) {
                const traitGroupSelect = document.getElementById(`id_avatartraitoption_set-${formIndex}-trait_group`);
                const traitOptionSelect = document.getElementById(`id_avatartraitoption_set-${formIndex}-trait_option`);
                
                if (traitGroupSelect && traitOptionSelect && traitGroupSelect.value && traitOptionSelect.value) {
                    clearValidationErrors(formIndex);
                }
                formIndex++;
            } else {
                found = false;
            }
        }
    }, 1000);

    // Initialize everything
    initializeAllInlineForms();
    handleDynamicInlines();
    // Initial availability update
    setTimeout(() => updateTraitGroupAvailability(), 100);
});