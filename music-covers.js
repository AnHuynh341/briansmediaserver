// Cover discovery only runs during upload or an administrator's refresh.
const MUSIC_UPLOAD_WORKER = 'https://main.meochon341.workers.dev';
const VIDEO_ID_PATTERN = /^[A-Za-z0-9_-]{11}$/;

function youtubeSourceId(source) {
    if (!source) return '';
    if (VIDEO_ID_PATTERN.test(source)) return source;
    try {
        const url = new URL(source);
        if (!['http:', 'https:'].includes(url.protocol)) return '';
        let id = '';
        if (url.hostname === 'youtu.be') id = url.pathname.slice(1);
        if (['youtube.com', 'www.youtube.com', 'm.youtube.com', 'music.youtube.com'].includes(url.hostname)) {
            if (url.pathname === '/watch') id = url.searchParams.get('v') || '';
            else id = url.pathname.match(/^\/(?:shorts|embed|live)\/([^/]+)\/?$/)?.[1] || '';
        }
        return VIDEO_ID_PATTERN.test(id) ? id : '';
    } catch {
        return '';
    }
}

function filenameVideoId(name) {
    return getDisplayTrackName(name, '').match(/\[([A-Za-z0-9_-]{11})\]$/)?.[1] || '';
}

function coverTitle(value) {
    return normalizeComparableText(cleanCoverSearchText(value));
}

function appleSongMatches(result, title, artist) {
    return result.kind === 'song' && result.artworkUrl100 &&
        coverTitle(result.trackName) === title && normalizeComparableText(result.artistName) === artist;
}

function youtubePerformanceMatches(videoTitle, channelName, title, artist) {
    const actual = coverTitle(videoTitle);
    const channel = normalizeComparableText(channelName)
        .replace(/ (?:official youtube channel|official channel|official|topic)$/, '');
    // Match complete titles. Extra words such as "reaction", "live" or a
    // different performer's name can identify a different recording.
    const base = title.replace(/ (?:cover|歌ってみた)$/, '');
    const coverCredits = [base + ' cover by ' + artist, base + ' covered by ' + artist,
        base + ' ' + artist + ' cover', artist + ' cover ' + base];
    if (coverCredits.includes(actual)) return true;
    if (channel !== artist) return false;
    return [title, artist + ' ' + title, title + ' ' + artist, base + ' cover',
        'cover ' + base, base + ' 歌ってみた'].includes(actual);
}

function youtubeThumbs(id) {
    return ['maxresdefault', 'hqdefault'].map(size => `https://i.ytimg.com/vi/${id}/${size}.jpg`);
}

function archivedCover(title, artist) {
    if (typeof YOUTUBE_CHANNELS === 'undefined') return '';
    const matches = new Set();
    for (const channel of YOUTUBE_CHANNELS) {
        for (const video of channel.videos || []) {
            if (video.thumbnailPath && [channel.sourceName, channel.name].some(name =>
                youtubePerformanceMatches(video.title, name, title, artist))) {
                matches.add(resolveVideoMediaUrl(video.thumbnailPath));
            }
        }
    }
    return matches.size === 1 ? [...matches][0] : '';
}

function decodeYoutubeText(value) {
    const field = document.createElement('textarea');
    // Only decode character references, never interpret markup from the API.
    field.innerHTML = String(value || '').replace(/</g, '&lt;');
    return field.value;
}

async function searchYoutubeCover(title, artist, query, apiKey) {
    const params = new URLSearchParams({ part: 'snippet', type: 'video', maxResults: '10', q: query });
    const response = await fetch('https://www.googleapis.com/youtube/v3/search?' + params, {
        headers: { 'X-Goog-Api-Key': apiKey }, signal: AbortSignal.timeout(COVER_REQUEST_TIMEOUT_MS)
    });
    if (!response.ok) throw new Error(`YouTube search returned HTTP ${response.status}. Check the API key or use the original video link.`);
    const data = await response.json();
    const ids = new Set();
    for (const item of data.items || []) {
        const id = item.id?.videoId;
        if (VIDEO_ID_PATTERN.test(id || '') && youtubePerformanceMatches(
            decodeYoutubeText(item.snippet?.title), decodeYoutubeText(item.snippet?.channelTitle), title, artist
        )) ids.add(id);
    }
    return ids.size === 1 ? youtubeThumbs([...ids][0]) : [];
}

// Recording-level links can identify the exact YouTube upload without a search key.
let nextMusicBrainzRequest = 0;
async function musicBrainzRecording(path, params) {
    const start = Math.max(Date.now(), nextMusicBrainzRequest);
    nextMusicBrainzRequest = start + 1100;
    await wait(start - Date.now());
    const response = await fetch('https://musicbrainz.org/ws/2/recording/' + path + '?' + new URLSearchParams({
        ...params, fmt: 'json'
    }), { signal: AbortSignal.timeout(COVER_REQUEST_TIMEOUT_MS) });
    if (!response.ok) throw new Error(`MusicBrainz returned HTTP ${response.status}.`);
    return response.json();
}

async function linkedYoutubeCover(track, performer, title, artist) {
    // Quoted Lucene phrases use the untransliterated names supplied by the uploader.
    const quote = value => '"' + value.replace(/["\\]/g, '\\$&') + '"';
    const query = `recording:${quote(track)} AND artist:${quote(performer)}`;
    const data = await musicBrainzRecording('', { query, limit: '10' });
    const matches = (data.recordings || []).filter(recording => {
        const credit = (recording['artist-credit'] || []).map(part => part.name + (part.joinphrase || '')).join('');
        return coverTitle(recording.title) === title && normalizeComparableText(credit) === artist;
    });
    if (matches.length !== 1) return [];
    const recording = await musicBrainzRecording(encodeURIComponent(matches[0].id), { inc: 'url-rels' });
    const ids = new Set((recording.relations || []).map(relation => youtubeSourceId(relation.url?.resource)).filter(Boolean));
    return ids.size === 1 ? youtubeThumbs([...ids][0]) : [];
}

async function uploadMusicObject(fileName, contentType, body) {
    const clearance = await fetch(MUSIC_UPLOAD_WORKER, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ fileName, contentType }), signal: AbortSignal.timeout(15000)
    });
    if (!clearance.ok) throw new Error(`Upload authorization failed (HTTP ${clearance.status}).`);
    const { uploadUrl, publicFileUrl } = await clearance.json();
    if (!uploadUrl || !publicFileUrl) throw new Error('Storage did not return an upload and public URL.');
    const response = await fetch(uploadUrl, { method: 'PUT', headers: { 'Content-Type': contentType }, body });
    if (!response.ok) throw new Error(`R2 upload failed (HTTP ${response.status}).`);
    return publicFileUrl;
}

async function readCoverImage(url) {
    const response = await fetch(url, { credentials: 'omit', signal: AbortSignal.timeout(COVER_REQUEST_TIMEOUT_MS) });
    if (!response.ok) return null;
    const blob = await response.blob();
    const extension = { 'image/jpeg': 'jpg', 'image/png': 'png', 'image/webp': 'webp' }[blob.type];
    if (!extension || !blob.size || blob.size > 8 * 1024 * 1024) return null;
    const image = await createImageBitmap(blob);
    // YouTube can serve a tiny generic image for an unavailable thumbnail.
    const minimumWidth = new URL(url).hostname === 'i.ytimg.com' ? 240 : 90;
    const usable = image.width >= minimumWidth && image.height >= 90;
    image.close();
    return usable ? { blob, extension } : null;
}

async function saveFirstCover(urls, currentCover = '') {
    for (const url of new Set(urls)) {
        let image;
        try {
            image = await readCoverImage(url);
        } catch {
            continue; // Try the next resolution if this image can't be read.
        }
        if (!image) continue;
        const digest = await crypto.subtle.digest('SHA-256', await image.blob.arrayBuffer());
        const hash = Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2, '0')).join('');
        const name = `cover-${hash}.${image.extension}`;
        if (currentCover && !trackNeedsCoverRefresh({ coverUrl: currentCover }) && new URL(currentCover).pathname.endsWith(name)) {
            try {
                const existing = await fetch(currentCover, { method: 'HEAD', signal: AbortSignal.timeout(COVER_REQUEST_TIMEOUT_MS) });
                if (existing.ok) return currentCover;
            } catch {
                // Repair a missing or unreadable copy through the upload path.
            }
        }
        return uploadMusicObject(name, image.blob.type, image.blob);
    }
    return '';
}

async function fetchCoverArt(trackName, artistName, sourceId = '', currentCover = '') {
    const id = sourceId || filenameVideoId(trackName);
    if (id) {
        const saved = await saveFirstCover(youtubeThumbs(id), currentCover);
        if (!saved) throw new Error('The source video has no accessible thumbnail.');
        return saved;
    }
    const artist = normalizeComparableText(artistName);
    let searchTitle = cleanCoverSearchText(trackName);
    // Accept the common "performer - song" filename, retaining version labels.
    const parts = cleanCoverSearchText(trackName).split(/\s+[-–—]\s+/);
    if (parts.length > 1 && normalizeComparableText(parts[0]) === artist) searchTitle = parts.slice(1).join(' - ');
    const title = coverTitle(searchTitle);
    if (!title || !artist || artist === 'unknown artist') return '';

    const archived = archivedCover(title, artist);
    if (archived) {
        const saved = await saveFirstCover([archived], currentCover);
        if (saved) return saved;
    }

    const countries = containsJapaneseText(trackName + artistName) ? ['JP', 'US'] : ['US', 'JP'];
    const query = `${searchTitle} ${artistName}`;
    for (const country of countries) {
        let data;
        try {
            data = await requestItunesSearch(query, country);
        } catch (error) {
            console.warn('Apple cover search unavailable:', error.message);
            continue;
        }
        const result = (data.results || []).find(song => appleSongMatches(song, title, artist));
        if (result) {
            const saved = await saveFirstCover([upgradeArtworkUrl(result.artworkUrl100, 600), result.artworkUrl100], currentCover);
            if (saved) return saved;
        }
    }

    let linked = [];
    try {
        linked = await linkedYoutubeCover(searchTitle, artistName, title, artist);
    } catch (error) {
        console.warn('MusicBrainz cover search unavailable:', error.message);
    }
    if (linked.length) {
        const saved = await saveFirstCover(linked, currentCover);
        if (saved) return saved;
    }

    const key = localStorage.getItem('youtubeCoverApiKey');
    if (!key) return '';
    return saveFirstCover(await searchYoutubeCover(title, artist, query, key), currentCover);
}
