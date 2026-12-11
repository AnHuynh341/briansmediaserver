// =========================================================================
// TRACK TITLE DISPLAY UTILITIES
// =========================================================================

/**
 * Removes one or more trailing audio extensions from a visible track title.
 * Examples: "Song.flac" -> "Song", "Song.flac.mp3" -> "Song".
 * The stored file URL and storage filename are never changed.
 */
function getDisplayTrackName(value, fallback = 'Unknown Track') {
    let cleaned = String(value || '').trim();
    const audioExtension = /\.(?:mp3|flac|wav|m4a|aac|ogg|oga|opus|wma|alac|aiff?|ape)$/i;

    while (audioExtension.test(cleaned)) {
        cleaned = cleaned.replace(audioExtension, '').trim();
    }

    return cleaned || fallback;
}

// =========================================================================
// COVER ART UTILITIES
// =========================================================================

let lastCoverLookupAt = 0;
let bulkCoverRefreshRunning = false;
const COVER_LOOKUP_INTERVAL_MS = 3200;
const COVER_REQUEST_TIMEOUT_MS = 9000;

function escapeCoverText(value) {
    return String(value || '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#039;');
}

/**
 * Creates a local SVG placeholder. It never contacts another website, so a
 * failed cover URL cannot turn into another broken-image icon.
 */
function createCoverPlaceholder(trackName = 'No Cover') {
    const shortName = getDisplayTrackName(trackName, 'No Cover').slice(0, 28);
    const safeName = escapeCoverText(shortName);

    const svg = `
        <svg xmlns="http://www.w3.org/2000/svg" width="600" height="600" viewBox="0 0 600 600">
            <defs>
                <linearGradient id="g" x1="0" y1="0" x2="1" y2="1">
                    <stop offset="0" stop-color="#11112b"/>
                    <stop offset="1" stop-color="#050510"/>
                </linearGradient>
            </defs>
            <rect width="600" height="600" fill="url(#g)"/>
            <circle cx="300" cy="250" r="112" fill="none" stroke="#00e5ff" stroke-opacity="0.30" stroke-width="8"/>
            <text x="300" y="292" text-anchor="middle" font-family="Arial, sans-serif" font-size="132" fill="#00e5ff">♪</text>
            <text x="300" y="430" text-anchor="middle" font-family="Arial, sans-serif" font-size="28" fill="#8b8bae">${safeName}</text>
        </svg>
    `;

    return `data:image/svg+xml;charset=UTF-8,${encodeURIComponent(svg)}`;
}

function normalizeCoverUrl(url) {
    if (typeof url !== 'string') return '';

    const trimmed = url.trim();
    if (!trimmed) return '';

    if (trimmed === 'local-placeholder') return '';

    // The old remote placeholder was itself unreliable. Treat it as missing.
    if (trimmed.includes('via.placeholder.com')) return '';

    return trimmed.replace(/^http:\/\//i, 'https://');
}

/**
 * Assigns an image URL with a guaranteed local fallback.
 */
function setCoverImage(imageElement, coverUrl, trackName = 'No Cover') {
    if (!imageElement) return;

    const fallback = createCoverPlaceholder(trackName);
    const normalizedUrl = normalizeCoverUrl(coverUrl);

    imageElement.onerror = () => {
        imageElement.onerror = null;
        imageElement.src = fallback;
    };

    imageElement.src = normalizedUrl || fallback;
}

function wait(milliseconds) {
    return new Promise(resolve => setTimeout(resolve, milliseconds));
}

async function throttleCoverLookup() {
    const elapsed = Date.now() - lastCoverLookupAt;
    const remaining = COVER_LOOKUP_INTERVAL_MS - elapsed;

    if (remaining > 0) {
        await wait(remaining);
    }

    lastCoverLookupAt = Date.now();
}

function cleanCoverSearchText(value) {
    return getDisplayTrackName(value, '').normalize('NFKC')
        .replace(/\s*[[(【](?:official (?:music video|video|audio)|lyrics? video|MV|PV)[\])】]/gi, '')
        .replace(/\s+(?:official (?:music video|video|audio)|lyrics? video|MV|PV)$/i, '')
        .trim();
}

function containsJapaneseText(value) {
    return /[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uff66-\uff9f]/u.test(String(value || ''));
}

function katakanaToHiragana(value) {
    return String(value || '').replace(/[\u30a1-\u30f6]/g, character =>
        String.fromCharCode(character.charCodeAt(0) - 0x60)
    );
}

/**
 * Produces a comparison-safe title while preserving every writing system.
 * NFKC also converts full-width Latin text and half-width Katakana into their
 * normal forms. Katakana is converted to Hiragana so equivalent Japanese
 * spellings compare more consistently.
 */
function normalizeComparableText(value) {
    return katakanaToHiragana(
        String(value || '')
            .normalize('NFKC')
            .normalize('NFD')
            .replace(/[\u0300-\u036f]/g, '')
            .toLowerCase()
    )
        .replace(/[’'`]/g, '')
        .replace(/[^\p{L}\p{N}]+/gu, ' ')
        .replace(/\s+/g, ' ')
        .trim();
}

function upgradeArtworkUrl(url, size = 600) {
    const normalized = normalizeCoverUrl(url);
    if (!normalized) return '';

    return normalized.replace(
        /\/\d+x\d+[^/]*\.(jpg|jpeg|png)(?:\?.*)?$/i,
        `/${size}x${size}bb.$1`
    );
}

async function requestItunesSearch(searchText, country = 'US') {
    await throttleCoverLookup();

    const params = new URLSearchParams({
        term: searchText,
        country,
        media: 'music',
        entity: 'song',
        limit: '25',
        lang: country === 'JP' ? 'ja_jp' : 'en_us'
    });

    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), COVER_REQUEST_TIMEOUT_MS);

    try {
        const response = await fetch(`https://itunes.apple.com/search?${params.toString()}`, {
            method: 'GET',
            mode: 'cors',
            cache: 'no-store',
            signal: controller.signal,
            headers: { Accept: 'application/json' }
        });

        if (response.status === 429) {
            throw new Error('Apple cover lookup rate limit reached');
        }

        if (!response.ok) {
            throw new Error(`Apple cover lookup returned HTTP ${response.status}`);
        }

        return await response.json();
    } finally {
        clearTimeout(timeout);
    }
}

async function fetchTracks() {
    try {
        const response = await databases.listDocuments(DATABASE_ID, COLLECTION_ID, [
            Query.orderAsc("$createdAt"),
            Query.limit(500)
        ]);

        allTracks = response.documents.map(doc => ({
            id: doc.$id,
            name: doc.name,
            artist: doc.artist,
            genre: doc.genre,
            file: doc.fileUrl,
            coverUrl: doc.coverUrl || 'local-placeholder',
            cover: normalizeCoverUrl(doc.coverUrl) || createCoverPlaceholder(doc.name),
            createdAt: doc.$createdAt
        }));

        if (allTracks.length > 0 && !audio.src) {
            if (typeof loadTrack === 'function') loadTrack(0, false);
        }

        if (currentViewPlaylistIndex === -1) {
            currentPlaylistTracks = [...allTracks];
        } else if (typeof loadPlaylist === 'function') {
            loadPlaylist(currentViewPlaylistIndex);
        }

        if (typeof renderRecentlyUploaded === 'function') renderRecentlyUploaded();
        if (typeof renderTrackList === 'function') renderTrackList();
    } catch (error) {
        console.error("Appwrite Fetch Error:", error);
    }
}

async function fetchPlaylists() {
    try {
        // Remember the selected document before rebuilding and sorting the array.
        // This prevents the active sidebar item from jumping after a save/refresh.
        const activePlaylistId = currentViewPlaylistIndex > -1
            ? userPlaylists[currentViewPlaylistIndex]?.id
            : null;

        // Every signed-in site user may browse and play every playlist.
        // Ownership is still checked by the edit/sort UI before modification.
        const response = await databases.listDocuments(
            DATABASE_ID,
            PLAYLIST_COLLECTION_ID,
            [Query.limit(500)]
        );

        userPlaylists = response.documents
            .map(doc => ({
                id: doc.$id,
                name: doc.name,
                ids: Array.isArray(doc.trackIds) ? doc.trackIds : [],
                owner: doc.owner || 'unknown'
            }))
            .sort((a, b) => {
                const aIsMine = a.owner === currentUser;
                const bIsMine = b.owner === currentUser;

                // The current user's playlists always stay above shared playlists.
                if (aIsMine !== bIsMine) return aIsMine ? -1 : 1;

                // Shared playlists are grouped by owner, then alphabetically by name.
                const ownerOrder = String(a.owner).localeCompare(
                    String(b.owner),
                    undefined,
                    { sensitivity: 'base' }
                );

                if (ownerOrder !== 0) return ownerOrder;

                return String(a.name).localeCompare(
                    String(b.name),
                    undefined,
                    { sensitivity: 'base' }
                );
            });

        if (activePlaylistId) {
            currentViewPlaylistIndex = userPlaylists.findIndex(
                playlist => playlist.id === activePlaylistId
            );
        }

        if (typeof renderPlaylists === 'function') renderPlaylists();
    } catch (error) {
        console.error("Playlist Fetch Error:", error);
    }
}


// =========================================================================
// 2. PLAYLIST MODALS
// =========================================================================
function openPlaylistModal() {
    document.getElementById('modalTitle').innerText = 'CREATE NEW PLAYLIST';
    document.getElementById('newPlaylistName').value = '';
    document.getElementById('editPlaylistIndex').value = -1;
    buildModalTrackList([]);
    document.getElementById('playlistModal').classList.remove('hidden');
}

function openEditModal() {
    if (currentViewPlaylistIndex === -1) {
        return alert("Please select a collection first.");
    }

    const pl = userPlaylists[currentViewPlaylistIndex];

    if (!pl || pl.owner !== currentUser) {
        return alert("You can only edit your own collection.");
    }

    document.getElementById('modalTitle').innerText = `EDITING: ${pl.name.toUpperCase()}`;
    document.getElementById('newPlaylistName').value = pl.name;
    document.getElementById('editPlaylistIndex').value = currentViewPlaylistIndex;
    buildModalTrackList(pl.ids);
    document.getElementById('playlistModal').classList.remove('hidden');
}

function buildModalTrackList(selectedIds) {
    const trackArea = document.getElementById('modalTrackSelection');
    if (!trackArea) return;

    const selectedSet = new Set(selectedIds);
    trackArea.innerHTML = '';

    allTracks.forEach(track => {
        const label = document.createElement('label');
        label.className = 'track-checkbox-item';

        const checkbox = document.createElement('input');
        checkbox.type = 'checkbox';
        checkbox.className = 'playlist-checkbox';
        checkbox.value = track.id;
        checkbox.checked = selectedSet.has(track.id);

        const trackName = document.createElement('span');
        trackName.style.flex = '1';
        trackName.style.whiteSpace = 'nowrap';
        trackName.style.overflow = 'hidden';
        trackName.style.textOverflow = 'ellipsis';
        trackName.innerText = getDisplayTrackName(track.name);

        const genre = document.createElement('span');
        genre.className = 'track-genre';
        genre.innerText = track.genre || 'Other';

        label.appendChild(checkbox);
        label.appendChild(trackName);
        label.appendChild(genre);
        trackArea.appendChild(label);
    });
}

function closePlaylistModal() {
    document.getElementById('playlistModal').classList.add('hidden');
}

async function savePlaylist() {
    const nameInput = document.getElementById('newPlaylistName').value.trim();
    const editIndex = Number.parseInt(document.getElementById('editPlaylistIndex').value, 10);
    const checkboxes = document.querySelectorAll('.playlist-checkbox:checked');
    const checkedIds = Array.from(checkboxes, checkbox => checkbox.value);

    if (!nameInput) return alert("Collection name is required.");
    if (checkedIds.length === 0) return alert("Please select at least one signal.");

    let selectedIds;

    if (editIndex > -1) {
        const existingPlaylist = userPlaylists[editIndex];

        if (!existingPlaylist || existingPlaylist.owner !== currentUser) {
            return alert("You can only edit your own collection.");
        }

        const existingIds = Array.isArray(existingPlaylist.ids)
            ? existingPlaylist.ids
            : [];

        // Preserve the playlist's existing manual order for songs that remain checked.
        const preservedExistingOrder = existingIds.filter(trackId =>
            checkedIds.includes(trackId)
        );

        // Newly selected songs are appended to the end in database/upload order.
        const newlyAddedIds = checkedIds.filter(trackId =>
            !existingIds.includes(trackId)
        );

        selectedIds = [
            ...preservedExistingOrder,
            ...newlyAddedIds
        ];
    } else {
        selectedIds = checkedIds;
    }

    const btn = document.getElementById('modalSaveBtn');
    let savedPlaylistId = null;

    try {
        if (btn) {
            btn.disabled = true;
            btn.innerText = "SAVING...";
        }

        if (editIndex > -1) {
            savedPlaylistId = userPlaylists[editIndex].id;

            await databases.updateDocument(
                DATABASE_ID,
                PLAYLIST_COLLECTION_ID,
                savedPlaylistId,
                {
                    name: nameInput,
                    trackIds: selectedIds
                }
            );
        } else {
            const createdPlaylist = await databases.createDocument(
                DATABASE_ID,
                PLAYLIST_COLLECTION_ID,
                ID.unique(),
                {
                    name: nameInput,
                    trackIds: selectedIds,
                    owner: currentUser
                }
            );

            savedPlaylistId = createdPlaylist.$id;
        }

        closePlaylistModal();
        await fetchPlaylists();

        if (editIndex > -1 && savedPlaylistId && typeof loadPlaylist === 'function') {
            const refreshedIndex = userPlaylists.findIndex(pl => pl.id === savedPlaylistId);
            if (refreshedIndex > -1) loadPlaylist(refreshedIndex);
        }
    } catch (error) {
        console.error("Playlist Save Error:", error);
        alert("Database Error: " + error.message);
    } finally {
        if (btn) {
            btn.disabled = false;
            btn.innerText = "Save Playlist";
        }
    }
}


// =========================================================================
// 3. PLAYLIST SORTING
// =========================================================================
let playlistSortDraft = [];
let playlistSortKey = null;
let playlistSortDirection = 1;
let draggedPlaylistTrackId = null;

function openSortPlaylistModal() {
    if (currentViewPlaylistIndex === -1) {
        return alert("Please select a collection first.");
    }

    const playlist = userPlaylists[currentViewPlaylistIndex];

    if (!playlist) {
        return alert("Playlist could not be found.");
    }

    if (playlist.owner !== currentUser) {
        return alert("You can only sort your own collection.");
    }

    // Map through playlist.ids so the currently saved manual order is preserved.
    playlistSortDraft = playlist.ids
        .map(trackId => allTracks.find(track => track.id === trackId))
        .filter(Boolean);

    playlistSortKey = null;
    playlistSortDirection = 1;
    draggedPlaylistTrackId = null;

    const title = document.getElementById('sortPlaylistTitle');
    if (title) title.innerText = `SORTING: ${playlist.name.toUpperCase()}`;

    updateSortButtonLabels();
    renderSortPlaylistList();
    document.getElementById('sortPlaylistModal').classList.remove('hidden');
}

function closeSortPlaylistModal() {
    document.getElementById('sortPlaylistModal').classList.add('hidden');

    // Closing without Save discards the draft and leaves Appwrite untouched.
    playlistSortDraft = [];
    playlistSortKey = null;
    playlistSortDirection = 1;
    draggedPlaylistTrackId = null;
}

function quickSortPlaylist(key) {
    if (playlistSortKey === key) {
        playlistSortDirection *= -1;
    } else {
        playlistSortKey = key;
        playlistSortDirection = 1;
    }

    const direction = playlistSortDirection;
    const textCompare = new Intl.Collator(undefined, {
        sensitivity: 'base',
        numeric: true
    });

    playlistSortDraft.sort((trackA, trackB) => {
        let result = 0;

        if (key === 'name') {
            result = textCompare.compare(trackA.name || '', trackB.name || '');
        } else if (key === 'artist') {
            result = textCompare.compare(trackA.artist || '', trackB.artist || '');

            if (result === 0) {
                result = textCompare.compare(trackA.name || '', trackB.name || '');
            }
        } else if (key === 'createdAt') {
            const dateA = Date.parse(trackA.createdAt || '') || 0;
            const dateB = Date.parse(trackB.createdAt || '') || 0;
            result = dateA - dateB;

            if (result === 0) {
                result = textCompare.compare(trackA.name || '', trackB.name || '');
            }
        }

        return result * direction;
    });

    updateSortButtonLabels();
    renderSortPlaylistList();
}

function updateSortButtonLabels() {
    const nameButton = document.getElementById('sortByNameBtn');
    const artistButton = document.getElementById('sortByArtistBtn');
    const uploadedButton = document.getElementById('sortByUploadedBtn');

    const arrowFor = key => {
        if (playlistSortKey !== key) return '↑';
        return playlistSortDirection === 1 ? '↑' : '↓';
    };

    if (nameButton) nameButton.innerText = `A-Z ${arrowFor('name')}`;
    if (artistButton) artistButton.innerText = `Artist ${arrowFor('artist')}`;
    if (uploadedButton) uploadedButton.innerText = `Uploaded Time ${arrowFor('createdAt')}`;
}

function renderSortPlaylistList() {
    const list = document.getElementById('sortPlaylistList');
    if (!list) return;

    list.innerHTML = '';

    if (playlistSortDraft.length === 0) {
        list.innerHTML = `
            <div style="padding:25px; text-align:center; color:var(--text-sub);">
                This playlist contains no available tracks.
            </div>
        `;
        return;
    }

    playlistSortDraft.forEach((track, index) => {
        const row = document.createElement('div');
        row.className = 'sort-track-row';
        row.draggable = true;
        row.dataset.trackId = track.id;

        const position = document.createElement('span');
        position.className = 'sort-track-position';
        position.innerText = String(index + 1);

        const title = document.createElement('span');
        title.className = 'sort-track-title';

        const handle = document.createElement('i');
        handle.className = 'fas fa-grip-lines';
        handle.setAttribute('aria-hidden', 'true');

        const titleText = document.createElement('span');
        titleText.innerText = getDisplayTrackName(track.name);

        title.appendChild(handle);
        title.appendChild(titleText);

        const artist = document.createElement('span');
        artist.className = 'sort-track-artist';
        artist.innerText = track.artist || 'Unknown Artist';

        row.appendChild(position);
        row.appendChild(title);
        row.appendChild(artist);

        row.addEventListener('dragstart', handlePlaylistDragStart);
        row.addEventListener('dragover', handlePlaylistDragOver);
        row.addEventListener('drop', handlePlaylistDrop);
        row.addEventListener('dragend', handlePlaylistDragEnd);

        list.appendChild(row);
    });
}

function handlePlaylistDragStart(event) {
    const row = event.currentTarget;

    draggedPlaylistTrackId = row.dataset.trackId;
    row.classList.add('dragging');

    event.dataTransfer.effectAllowed = 'move';
    event.dataTransfer.setData('text/plain', draggedPlaylistTrackId);
}

function handlePlaylistDragOver(event) {
    event.preventDefault();
    event.dataTransfer.dropEffect = 'move';
}

function handlePlaylistDrop(event) {
    event.preventDefault();

    const targetRow = event.currentTarget;
    const targetTrackId = targetRow.dataset.trackId;
    const draggedTrackId =
        event.dataTransfer.getData('text/plain') || draggedPlaylistTrackId;

    if (!draggedTrackId || !targetTrackId || draggedTrackId === targetTrackId) {
        return;
    }

    const draggedIndex = playlistSortDraft.findIndex(
        track => track.id === draggedTrackId
    );

    if (draggedIndex === -1) return;

    const targetBox = targetRow.getBoundingClientRect();
    const insertAfter = event.clientY > targetBox.top + targetBox.height / 2;
    const [movedTrack] = playlistSortDraft.splice(draggedIndex, 1);

    // Find the target again after removing the dragged track because indexes may shift.
    const newTargetIndex = playlistSortDraft.findIndex(
        track => track.id === targetTrackId
    );

    if (newTargetIndex === -1) {
        playlistSortDraft.push(movedTrack);
    } else {
        const insertionIndex = newTargetIndex + (insertAfter ? 1 : 0);
        playlistSortDraft.splice(insertionIndex, 0, movedTrack);
    }

    // Manual dragging breaks the strict automatic-sort state.
    playlistSortKey = null;
    playlistSortDirection = 1;

    updateSortButtonLabels();
    renderSortPlaylistList();
}

function handlePlaylistDragEnd() {
    draggedPlaylistTrackId = null;

    document.querySelectorAll('.sort-track-row.dragging').forEach(row => {
        row.classList.remove('dragging');
    });
}

async function saveSortedPlaylist() {
    const playlist = userPlaylists[currentViewPlaylistIndex];

    if (!playlist) {
        return alert("Playlist could not be found.");
    }

    if (playlist.owner !== currentUser) {
        return alert("You can only sort your own collection.");
    }

    const sortedTrackIds = playlistSortDraft.map(track => track.id);

    if (sortedTrackIds.length === 0) {
        return alert("The playlist cannot be saved empty.");
    }

    const saveButton = document.getElementById('saveSortPlaylistBtn');

    try {
        if (saveButton) {
            saveButton.disabled = true;
            saveButton.innerText = 'SAVING...';
        }

        await databases.updateDocument(
            DATABASE_ID,
            PLAYLIST_COLLECTION_ID,
            playlist.id,
            { trackIds: sortedTrackIds }
        );

        // Keep the local state synchronized immediately.
        playlist.ids = [...sortedTrackIds];
        currentPlaylistTracks = sortedTrackIds
            .map(trackId => allTracks.find(track => track.id === trackId))
            .filter(Boolean);

        closeSortPlaylistModal();

        if (typeof renderPlaylists === 'function') renderPlaylists();
        if (typeof renderTrackList === 'function') renderTrackList();
    } catch (error) {
        console.error('Playlist Sort Save Error:', error);
        alert('Failed to save playlist order: ' + error.message);
    } finally {
        if (saveButton) {
            saveButton.disabled = false;
            saveButton.innerText = 'Save Order';
        }
    }
}


// =========================================================================
// 4. UPLOAD ENGINE
// =========================================================================
async function triggerUpload() {
    const btn = document.getElementById('startUploadBtn');
    if (btn) btn.disabled = true;

    const fileInput = document.getElementById('uploadFileInput');
    const files = fileInput ? fileInput.files : [];

    const artistName = document.getElementById('uploadArtistName').value.trim() || "Unknown Artist";
    const genre = document.getElementById('uploadGenre').value || "J-POP";
    const customTrackName = document.getElementById('uploadTrackName').value.trim();

    const source = document.getElementById('uploadCoverSource').value.trim();
    const status = document.getElementById('uploadStatus');

    if (files.length === 0) {
        alert("Please select at least one file.");
        if (btn) btn.disabled = false;
        return;
    }

    try {
        if (source && (files.length !== 1 || !youtubeSourceId(source))) {
            throw new Error('Enter a YouTube video link or ID for a single audio file.');
        }
        let successCount = 0;
        let missingCovers = 0;
        let coverMessage = '';

        for (let i = 0; i < files.length; i++) {
            const file = files[i];
            const requestedTrackName = (files.length === 1 && customTrackName)
                ? customTrackName
                : file.name;
            const trackName = getDisplayTrackName(requestedTrackName, `Track ${i + 1}`);

            const cleanMimeType = file.type || (
                file.name.toLowerCase().endsWith('.flac')
                    ? "audio/flac"
                    : "audio/mpeg"
            );

            const fileExtension = file.name.split('.').pop().toLowerCase();
            const safeStorageName = `track-${Date.now()}-${i}.${fileExtension}`;

            if (status) status.innerText = `UPLOADING ${trackName}...`;
            const publicFileUrl = await uploadMusicObject(safeStorageName, cleanMimeType, file);

            if (status) status.innerText = 'Finding and saving cover art…';
            let fetchedCover = '';
            try {
                fetchedCover = await fetchCoverArt(trackName, artistName, youtubeSourceId(source) || filenameVideoId(file.name));
            } catch (error) {
                console.warn('Cover lookup or storage failed:', error.message);
                coverMessage = error.message;
            }
            if (!fetchedCover) missingCovers++;

            if (status) status.innerText = `SAVING METADATA...`;

            await databases.createDocument(
                DATABASE_ID,
                COLLECTION_ID,
                ID.unique(),
                {
                    name: trackName,
                    artist: artistName,
                    genre: genre,
                    fileUrl: publicFileUrl,
                    coverUrl: fetchedCover || 'local-placeholder'
                }
            );

            successCount++;
        }

        if (status) {
            status.innerText = `✅ SUCCESS! ${successCount} track(s) added.`;
            status.style.color = "var(--success)";
            if (missingCovers) {
                status.innerText += ` ${missingCovers} without saved artwork. ${coverMessage || 'No confident match.'} Use the track’s cover button to retry.`;
            }
        }

        if (missingCovers) {
            await fetchTracks();
            if (fileInput) fileInput.value = '';
            for (const field of ['uploadCoverSource', 'uploadTrackName']) document.getElementById(field).value = '';
            document.getElementById('fileNameDisplay').innerText = '';
            if (btn) btn.disabled = false;
            return;
        }
        setTimeout(() => {
            closeUploadModal();
            fetchTracks();
            if (btn) btn.disabled = false;
        }, 2000);
    } catch (error) {
        console.error("UPLOAD ERROR:", error);

        if (status) {
            status.innerText = `❌ ERROR: ${error.message}`;
            status.style.color = "var(--error)";
        }

        if (btn) btn.disabled = false;
    }
}


// =========================================================================
// 6. EXISTING COVER REFRESH
// =========================================================================
function trackNeedsCoverRefresh(track) {
    try {
        return !/cover-[a-f0-9]{64}\.(?:jpg|png|webp)$/i.test(new URL(track.coverUrl).pathname);
    } catch {
        return true;
    }
}

function updateTrackCoverInMemory(trackId, coverUrl) {
    const track = allTracks.find(item => item.id === trackId);
    if (!track) return;

    track.coverUrl = coverUrl;
    track.cover = normalizeCoverUrl(coverUrl) || createCoverPlaceholder(track.name);

    const playingTrack = allTracks[currentTrackIndex];
    if (playingTrack && playingTrack.id === trackId) {
        setCoverImage(document.getElementById('npCover'), coverUrl, track.name);
    }

    if (typeof renderRecentlyUploaded === 'function') renderRecentlyUploaded();
}

async function refetchTrackCover(trackId, buttonElement = null) {
    if (currentUserRole !== 'admin') {
        alert('Security Clearance Required.');
        return false;
    }

    const track = allTracks.find(item => item.id === trackId);
    if (!track) {
        alert('Track could not be found in the current database view.');
        return false;
    }

    const originalHtml = buttonElement ? buttonElement.innerHTML : '';
    const originalTitle = buttonElement ? buttonElement.title : '';
    let refreshedSuccessfully = false;

    if (buttonElement) {
        buttonElement.disabled = true;
        buttonElement.innerHTML = '<i class="fas fa-circle-notch fa-spin"></i>';
        buttonElement.title = 'Searching for cover art...';
    }

    try {
        const help = 'Paste the YouTube video link, or leave it blank to search by title and artist.';
        const selection = typeof openAdminEditor === 'function'
            ? await openAdminEditor({ title: 'Refresh cover art', subtitle: help, submitLabel: 'Find and save cover',
                fields: [{ name: 'source', label: 'YouTube source (optional)', placeholder: 'https://youtu.be/…' }] })
            : { source: prompt(help, '') };
        if (selection?.source == null) return false;
        const source = selection.source.trim();
        const videoId = youtubeSourceId(source);
        if (source && !videoId) throw new Error('Enter a valid YouTube video link or ID.');
        const fetchedCover = await fetchCoverArt(track.name, track.artist, videoId, track.coverUrl);
        if (!fetchedCover) {
            if (buttonElement) buttonElement.title = 'No matching cover found';
            alert(`No usable cover was found for "${getDisplayTrackName(track.name)}" by ${track.artist}.`);
            return false;
        }

        await databases.updateDocument(
            DATABASE_ID,
            COLLECTION_ID,
            track.id,
            { coverUrl: fetchedCover }
        );

        updateTrackCoverInMemory(track.id, fetchedCover);
        if (typeof renderTrackList === 'function') renderTrackList();
        refreshedSuccessfully = true;

        if (buttonElement) {
            buttonElement.innerHTML = '<i class="fas fa-check"></i>';
            buttonElement.title = 'Cover refreshed';
            setTimeout(() => {
                buttonElement.innerHTML = originalHtml;
                buttonElement.title = originalTitle;
            }, 1500);
        }

        return true;
    } catch (error) {
        console.error('Cover refresh failed:', error);
        alert('Failed to refresh cover: ' + error.message);
        return false;
    } finally {
        if (buttonElement) {
            buttonElement.disabled = false;

            if (!refreshedSuccessfully) {
                buttonElement.innerHTML = originalHtml;
                buttonElement.title = originalTitle;
            }
        }
    }
}

async function refreshMissingCovers() {
    if (currentUserRole !== 'admin') {
        alert('Security Clearance Required.');
        return;
    }

    if (bulkCoverRefreshRunning) return;

    const button = document.getElementById('refreshMissingCoversBtn');
    const status = document.getElementById('adminCoverRefreshStatus');
    const candidates = allTracks.filter(trackNeedsCoverRefresh);

    if (candidates.length === 0) {
        if (status) {
            status.innerText = 'All loaded tracks already have saved cover images.';
            status.style.color = 'var(--success)';
        }
        return;
    }

    bulkCoverRefreshRunning = true;
    if (button) button.disabled = true;

    let refreshedCount = 0;
    let missingCount = 0;
    let failedCount = 0;
    let lastError = '';

    try {
        for (let index = 0; index < candidates.length; index++) {
            const track = candidates[index];

            if (status) {
                status.style.color = 'var(--text-sub)';
                status.innerText = `Searching [${index + 1}/${candidates.length}] ${getDisplayTrackName(track.name)} — ${track.artist}`;
            }

            try {
                const fetchedCover = await fetchCoverArt(track.name, track.artist);

                if (!fetchedCover) {
                    missingCount++;
                    continue;
                }

                await databases.updateDocument(
                    DATABASE_ID,
                    COLLECTION_ID,
                    track.id,
                    { coverUrl: fetchedCover }
                );

                updateTrackCoverInMemory(track.id, fetchedCover);
                refreshedCount++;
            } catch (trackError) {
                failedCount++;
                lastError = trackError.message;
                console.warn(`Could not refresh cover for ${track.name}:`, trackError);
            }
        }

        if (typeof renderTrackList === 'function') renderTrackList();

        if (status) {
            status.style.color = refreshedCount > 0 ? 'var(--success)' : 'var(--error)';
            status.innerText = `Cover refresh complete: ${refreshedCount} updated, ${missingCount} without a match.`;
            if (failedCount) status.innerText += ` ${failedCount} failed. ${lastError}`;
        }
    } finally {
        bulkCoverRefreshRunning = false;
        if (button) button.disabled = false;
    }
}


// =========================================================================
// 7. ADMIN FUNCTIONS
// =========================================================================
async function deleteTrack(trackId, trackName) {
    if (currentUserRole !== 'admin') {
        return alert("Security Clearance Required.");
    }

    if (!confirm(`Delete "${getDisplayTrackName(trackName)}" permanently?`)) return;

    try {
        await databases.deleteDocument(DATABASE_ID, COLLECTION_ID, trackId);
        fetchTracks();
    } catch (error) {
        console.error("Delete Error:", error);
        alert("Failed to delete signal.");
    }
}
