package studytrace.bridge;

import com.intellij.codeInsight.inline.completion.InlineCompletion;
import com.intellij.codeInsight.inline.completion.InlineCompletionEventType;
import com.intellij.codeInsight.inline.completion.InlineCompletionHandler;
import com.intellij.codeInsight.inline.completion.InlineCompletionInstallListener;
import com.intellij.codeInsight.inline.completion.render.InlineCompletionLineRenderer;
import com.intellij.codeInsight.inline.completion.session.InlineCompletionContext;
import com.intellij.codeInsight.inline.completion.session.InlineCompletionSession;
import com.intellij.codeInsight.lookup.LookupEx;
import com.intellij.codeInsight.lookup.LookupManager;
import com.intellij.ide.plugins.PluginManager;
import com.intellij.openapi.actionSystem.ActionManager;
import com.intellij.openapi.actionSystem.AnAction;
import com.intellij.openapi.actionSystem.AnActionEvent;
import com.intellij.openapi.actionSystem.DataContext;
import com.intellij.openapi.actionSystem.ActionUiKind;
import com.intellij.openapi.actionSystem.impl.SimpleDataContext;
import com.intellij.openapi.application.ApplicationManager;
import com.intellij.openapi.application.ModalityState;
import com.intellij.openapi.diagnostic.Logger;
import com.intellij.openapi.editor.Document;
import com.intellij.openapi.editor.Editor;
import com.intellij.openapi.editor.EditorFactory;
import com.intellij.openapi.editor.Inlay;
import com.intellij.openapi.editor.InlayModel;
import com.intellij.openapi.extensions.PluginDescriptor;
import com.intellij.openapi.fileEditor.FileEditor;
import com.intellij.openapi.fileEditor.FileEditorManager;
import com.intellij.openapi.fileEditor.TextEditor;
import com.intellij.openapi.project.Project;
import com.intellij.openapi.project.ProjectManager;
import com.intellij.openapi.startup.StartupActivity;
import com.intellij.openapi.wm.ToolWindow;
import com.intellij.openapi.wm.ToolWindowManager;
import com.intellij.openapi.wm.ToolWindowType;
import com.intellij.openapi.wm.WindowManager;
import com.intellij.openapi.wm.ex.ToolWindowEx;

import java.awt.Component;
import java.awt.Container;
import java.awt.Dialog;
import java.awt.Frame;
import java.awt.KeyboardFocusManager;
import java.awt.Point;
import java.awt.Rectangle;
import java.awt.Window;
import java.awt.event.HierarchyEvent;
import java.awt.event.HierarchyListener;
import java.io.IOException;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.IdentityHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.WeakHashMap;
import javax.swing.JComponent;
import javax.swing.JFrame;
import javax.swing.JLayeredPane;
import javax.swing.RootPaneContainer;
import javax.swing.SwingUtilities;
import javax.swing.Timer;

import java.lang.management.ManagementFactory;
import java.lang.management.MemoryPoolMXBean;
import java.lang.management.MemoryType;
import java.lang.management.MemoryUsage;
import java.net.StandardProtocolFamily;
import java.net.UnixDomainSocketAddress;
import java.nio.ByteBuffer;
import java.nio.channels.SelectionKey;
import java.nio.channels.Selector;
import java.nio.channels.ServerSocketChannel;
import java.nio.channels.SocketChannel;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.LinkOption;
import java.nio.file.Path;
import java.nio.file.attribute.PosixFilePermissions;

/** Starts one local socket for the IDE; no window or focus changes are needed. */
public final class BridgeStartup implements StartupActivity {
    private static final Logger LOG = Logger.getInstance(BridgeStartup.class);
    private static boolean started;

    @Override
    public void runActivity(Project project) {
        synchronized (BridgeStartup.class) {
            if (started) return;
            started = true;
        }
        Thread thread = new Thread(BridgeStartup::serve, "studytrace-codegrits-bridge");
        thread.setDaemon(true);
        thread.start();
    }

    private static volatile ServerSocketChannel current;

    // macOS removes old files from /tmp while the IDE keeps running for days. The watchdog closes the server when
    // its socket file disappears, and serve() then binds a new one, so the bridge never goes silent.
    private static void serve() {
        Path directory = Path.of("/tmp", "studytrace-" + System.getProperty("user.name"));
        Path socket = directory.resolve("codegrits.sock");
        Thread watchdog = new Thread(() -> watch(socket), "studytrace-codegrits-bridge-watchdog");
        watchdog.setDaemon(true);
        watchdog.start();
        while (true) {
            try {
                bindAndServe(directory, socket);
                LOG.info("StudyTrace bridge socket was removed; creating it again");
            } catch (IllegalStateException error) {
                LOG.warn("StudyTrace bridge failed to start", error);
                return;
            } catch (Exception error) {
                LOG.warn("StudyTrace bridge failed to start; retrying", error);
                pause(30_000);
            }
            pause(1_000);
        }
    }

    private static void watch(Path socket) {
        while (true) {
            pause(30_000);
            ServerSocketChannel server = current;
            if (server != null && server.isOpen() && !Files.exists(socket, LinkOption.NOFOLLOW_LINKS)) {
                try {
                    server.close();
                } catch (Exception ignored) {
                    // serve() notices the closed channel either way
                }
            }
        }
    }

    private static void pause(long millis) {
        try {
            Thread.sleep(millis);
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
        }
    }

    private static void bindAndServe(Path directory, Path socket) throws Exception {
        {
            if (!Files.exists(directory, LinkOption.NOFOLLOW_LINKS)) {
                Files.createDirectory(directory, PosixFilePermissions.asFileAttribute(PosixFilePermissions.fromString("rwx------")));
            }
            if (Files.isSymbolicLink(directory) || !Files.isDirectory(directory, LinkOption.NOFOLLOW_LINKS)
                || !Files.getOwner(directory, LinkOption.NOFOLLOW_LINKS).getName().equals(System.getProperty("user.name"))
                || !Files.getPosixFilePermissions(directory, LinkOption.NOFOLLOW_LINKS).equals(PosixFilePermissions.fromString("rwx------"))) {
                throw new IllegalStateException("Bridge directory must be owned by this user and private (0700): " + directory);
            }
            if (Files.exists(socket, LinkOption.NOFOLLOW_LINKS)) {
                try (SocketChannel probe = SocketChannel.open(StandardProtocolFamily.UNIX)) {
                    probe.connect(UnixDomainSocketAddress.of(socket));
                    throw new IllegalStateException("Another StudyTrace bridge is already running");
                } catch (java.net.ConnectException ignored) {
                    Files.delete(socket); // stale socket from an IDE that exited
                }
            }
            try (ServerSocketChannel server = ServerSocketChannel.open(StandardProtocolFamily.UNIX)) {
                server.bind(UnixDomainSocketAddress.of(socket));
                Files.setPosixFilePermissions(socket, PosixFilePermissions.fromString("rw-------"));
                current = server;
                while (server.isOpen()) {
                    try (SocketChannel client = server.accept()) {
                        String command = readCommand(client);
                        if (command == null) continue;
                        String[] response = new String[1];
                        if ("memory".equals(command)) {
                            response[0] = memory(); // needs no UI thread, so it answers while IntelliJ is busy
                        } else if ("layout".equals(command)) {
                            response[0] = layout(); // the UI thread's last snapshot: never waits for that thread
                        } else if (command.startsWith("suggestions")) {
                            response[0] = suggestions(command); // the events recorded so far: never waits for that thread
                        } else {
                            // ModalityState.any(): an open dialog (File > Open, Settings) must not hang the bridge.
                            // dispatch() itself refuses to start or stop tracking while a dialog is open.
                            ApplicationManager.getApplication().invokeAndWait(() -> response[0] = dispatch(command), ModalityState.any());
                        }
                        client.configureBlocking(true);
                        ByteBuffer data = StandardCharsets.UTF_8.encode(response[0] + "\n");
                        try {
                            while (data.hasRemaining()) client.write(data);
                        } catch (IOException gone) { // the caller stopped waiting (a layout request queued behind a slow start)
                            LOG.debug("StudyTrace bridge caller left before the answer", gone);
                        }
                    } catch (Exception error) {
                        if (server.isOpen()) LOG.warn("StudyTrace bridge request failed", error);
                    }
                }
            }
        }
    }

    private static String readCommand(SocketChannel client) throws Exception {
        client.configureBlocking(false);
        ByteBuffer input = ByteBuffer.allocate(64); // "suggestions BOOT_MS SEQ SINCE_MS" is the longest command
        long deadline = System.nanoTime() + 3_000_000_000L;
        try (Selector selector = Selector.open()) {
            client.register(selector, SelectionKey.OP_READ);
            while (System.nanoTime() < deadline && input.hasRemaining()) {
                long remaining = Math.max(1, (deadline - System.nanoTime()) / 1_000_000L);
                if (selector.select(remaining) == 0) continue;
                selector.selectedKeys().clear();
                int count = client.read(input);
                if (count < 0) return null;
                for (int i = 0; i < input.position(); i++) {
                    if (input.get(i) == '\n') {
                        input.flip();
                        byte[] data = new byte[i];
                        input.get(data);
                        return new String(data, StandardCharsets.US_ASCII);
                    }
                }
            }
        }
        return null;
    }

    /**
     * "ok memory LIVE MAX": heap in use after the last garbage collection, and the heap's limit. CodeGRITS keeps a
     * session's gaze in IntelliJ's heap until tracking stops, so StudyTrace warns before it runs out.
     */
    private static String memory() {
        long live = 0;
        for (MemoryPoolMXBean pool : ManagementFactory.getMemoryPoolMXBeans()) {
            if (pool.getType() != MemoryType.HEAP) continue;
            MemoryUsage afterCollection = pool.getCollectionUsage();
            if (afterCollection != null) live += afterCollection.getUsed();
        }
        if (live == 0) live = ManagementFactory.getMemoryMXBean().getHeapMemoryUsage().getUsed(); // no collection yet
        return "ok memory " + live + " " + Runtime.getRuntime().maxMemory();
    }

    private static final int LAYOUT_EVERY_MS = 500;
    private static final long LAYOUT_IDLE_MS = 300_000; // stop taking snapshots five minutes after the last request
    private static volatile String layoutSnapshot;
    private static volatile long layoutAsked;
    private static Timer layoutTimer; // these three only on the UI thread
    private static String layoutSeen;
    private static long layoutSince;

    /**
     * "ok layout {json}": where the project's window, its editors, its visible tool windows, and what IntelliJ shows
     * over them (the code completion list, popups, dialogs, a pending inline suggestion) were on the screen, in the
     * screen's points, as the UI thread last saw them (every 0.5 s while StudyTrace asks), and since when that layout
     * had held. Gaze outside the text editor is all CodeGRITS's "Out of Text Editor", and CodeGRITS maps gaze on
     * whatever covers the editor to the code beneath; this tells them apart.
     */
    private static String layout() {
        layoutAsked = System.currentTimeMillis();
        ApplicationManager.getApplication().invokeLater(BridgeStartup::takeSnapshots, ModalityState.any());
        String snapshot = layoutSnapshot;
        return snapshot == null ? "error No layout yet" : "ok layout " + snapshot;
    }

    private static void takeSnapshots() {
        if (layoutTimer != null) return;
        layoutTimer = new Timer(LAYOUT_EVERY_MS, event -> {
            long now = System.currentTimeMillis();
            if (now - layoutAsked > LAYOUT_IDLE_MS) {
                layoutTimer.stop();
                layoutTimer = null;
                layoutSnapshot = null;
                layoutSeen = null;
                return;
            }
            try {
                Suggestions.remeasure(); // a suggestion scrolled or moved with its window, or its tab hidden
            } catch (Throwable ignored) {
                // an IDE without IntelliJ's inline completion API
            }
            String seen = snapshot();
            if (seen != null && !seen.equals(layoutSeen)) layoutSince = now; // dated from the first snapshot showing it
            layoutSeen = seen;
            layoutSnapshot = seen == null ? null : "{\"taken_ms\":" + now + ",\"since_ms\":" + layoutSince + seen;
        });
        layoutTimer.setInitialDelay(0);
        layoutTimer.start();
    }

    // Which area is on top where they overlap. AWT gives no stacking order, so it follows from how IntelliJ shows them:
    // the active window is in front when it is a window of its own (a floating or "windowed" tool window, a detached
    // editor); a floating tool window that is not active stays above the project window that owns it; a sliding tool
    // window covers the docked ones and the editor inside the project window; any other window of its own is taken to
    // be behind the project window. Popups, dialogs and the completion list are kept above the window that owns them,
    // as a floating tool window is. StudyTrace's codegrits_control.LAYERS lists the same.
    private static final int BEHIND = 0, DOCKED = 1, SLIDING = 2, FLOATING = 3, ACTIVE = 4;
    private static final int MAX_AREAS = 64; // codegrits_control.MAX_LAYOUT_AREAS: StudyTrace takes no layout with more

    /** The JSON after "since_ms": the project window, then each area with its box and layer; null when not readable. */
    private static String snapshot() {
        try {
            Project[] projects = ProjectManager.getInstance().getOpenProjects();
            if (projects.length != 1) return null;
            Project project = projects[0];
            JFrame frame = WindowManager.getInstance().getFrame(project);
            if (frame == null || !frame.isShowing()) return null;
            Window active = KeyboardFocusManager.getCurrentKeyboardFocusManager().getActiveWindow();
            List<String> areas = new ArrayList<>();
            Set<Window> seen = Collections.newSetFromMap(new IdentityHashMap<>()); // windows already given an area
            for (FileEditor editor : FileEditorManager.getInstance(project).getSelectedEditors()) {
                try { // as for tool windows below: one editor that can't be read is left out
                    Component component = editor.getComponent();
                    add(areas, seen, "editor", component, component, frame, active, DOCKED, null);
                    if (editor instanceof TextEditor text) {
                        // the scopes' first lines kept at the editor's top, which CodeGRITS maps to the lines beneath
                        Component sticky = stickyLines(text.getEditor().getComponent());
                        if (sticky != null && sticky.getHeight() >= text.getEditor().getLineHeight()) {
                            add(areas, seen, "sticky_lines", sticky, sticky, frame, active, DOCKED, null);
                        }
                        try {
                            Suggestions.add(areas, seen, text.getEditor(), frame, active);
                        } catch (Throwable ignored) {
                            // an IDE without IntelliJ's inline completion API: no suggestion areas
                        }
                    }
                } catch (Throwable ignored) {
                    // evidence only
                }
            }
            ToolWindowManager tools = ToolWindowManager.getInstance(project);
            for (String id : tools.getToolWindowIds()) {
                try { // one tool window that can't be read is left out, not the whole layout
                    ToolWindow tool = tools.getToolWindow(id);
                    if (tool == null || !tool.isVisible()) continue; // before getComponent(): it loads hidden content
                    // The decorator holds the header (title, tabs, toolbar) and, when split, every cell; the
                    // component alone is the first cell's content and leaves the screen once the window is split.
                    Component shown = tool instanceof ToolWindowEx ex ? ex.getDecorator() : tool.getComponent();
                    ToolWindowType type = tool.getType();
                    int layer = type == ToolWindowType.FLOATING ? FLOATING : type == ToolWindowType.SLIDING ? SLIDING : DOCKED;
                    boolean ownWindow = type == ToolWindowType.FLOATING || type == ToolWindowType.WINDOWED;
                    add(areas, seen, "tool:" + id, shown, ownWindow ? SwingUtilities.getWindowAncestor(shown) : shown, frame, active, layer, null);
                } catch (Throwable ignored) {
                    // evidence only
                }
            }
            Component completion = null;
            try { // in a popup window of its own (IntelliJ 2026.1 forces one), which is then not reported again
                LookupEx lookup = LookupManager.getInstance(project).getActiveLookup();
                completion = lookup == null ? null : lookup.getComponent();
                if (completion != null) add(areas, seen, "completion", completion, completion, frame, active, FLOATING, null);
            } catch (Throwable ignored) {
                // evidence only
            }
            covering(areas, seen, completion, frame, active);
            return ",\"screen\":" + box(frame.getGraphicsConfiguration().getBounds())
                + ",\"frame\":" + box(new Rectangle(frame.getLocationOnScreen(), frame.getSize()))
                + ",\"areas\":[" + String.join(",", areas) + "]}";
        } catch (Throwable error) { // a layout is evidence, never a reason to disturb the IDE
            return null;
        }
    }

    /**
     * The rest of what IntelliJ draws over its windows: its other windows (popups and dialogs of their own: Search
     * Everywhere, the commit dialog, Settings), named by their Java type ("dialog", "window" for a frame, else "popup"),
     * and the popups in each window's layered pane (hints, quick documentation, notifications, a dialog's drop-down).
     * Each says its Java class, so that a pilot shows what covered the editor.
     */
    private static void covering(List<String> areas, Set<Window> seen, Component completion, JFrame frame, Window active) {
        for (Window window : Window.getWindows()) {
            try {
                if (!window.isShowing() || window.getOpacity() == 0f) continue; // an invisible window covers nothing
                if (window != frame && !seen.contains(window)) {
                    String name = window instanceof Dialog ? "dialog" : window instanceof Frame ? "window" : "popup";
                    int layer = window.getOwner() != null ? FLOATING : DOCKED;
                    add(areas, seen, name, window, window, frame, active, layer, window.getClass().getName());
                }
                if (!(window instanceof RootPaneContainer container)) continue;
                Rectangle whole = new Rectangle(window.getLocationOnScreen(), window.getSize());
                for (Component popup : container.getLayeredPane().getComponentsInLayer(JLayeredPane.POPUP_LAYER)) {
                    if (popup == completion || completion != null && SwingUtilities.isDescendingFrom(completion, popup)) continue;
                    // more than half the window is not a popup but some cover over it, which would hide the editor
                    if ((long) popup.getWidth() * popup.getHeight() * 2 > (long) whole.width * whole.height) continue;
                    add(areas, seen, "popup", popup, popup, frame, active, FLOATING, popup.getClass().getName());
                }
            } catch (Throwable ignored) {
                // evidence only
            }
        }
    }

    private static final String STICKY_LINES = "com.intellij.openapi.editor.impl.stickyLines.ui.StickyLinesPanel";

    /** The editor's sticky-lines panel (IntelliJ 2024.1 on), found by its class's name; null when it is not showing. */
    private static Component stickyLines(Component editor) {
        ArrayDeque<Component> queue = new ArrayDeque<>(List.of(editor));
        for (int looked = 0; !queue.isEmpty() && looked < 200; looked++) {
            Component component = queue.removeFirst();
            if (component.getClass().getName().equals(STICKY_LINES)) return component.isShowing() ? component : null;
            if (component instanceof Container container) Collections.addAll(queue, container.getComponents());
        }
        return null;
    }

    /** Adds the area that ``covered`` takes on the screen (a floating or windowed tool window: its whole window). */
    private static void add(List<String> areas, Set<Window> seen, String name, Component shown, Component covered, JFrame frame, Window active, int layer, String type) {
        if (shown == null || !shown.isShowing() || covered == null || covered.getWidth() <= 0 || covered.getHeight() <= 0) return;
        add(areas, seen, name, shown, new Rectangle(covered.getLocationOnScreen(), covered.getSize()), frame, active, layer, type);
    }

    /**
     * Adds ``box``, in the screen's points, as an area in ``shown``'s window, at ``layer`` within the project window,
     * with the Java class that drew it (``type``) when that says more than its name. A window of its own is ACTIVE when
     * it, or the window that owns it (a dialog's drop-down), has the focus.
     */
    private static void add(List<String> areas, Set<Window> seen, String name, Component shown, Rectangle box, JFrame frame, Window active, int layer, String type) {
        if (areas.size() >= MAX_AREAS || box.width <= 0 || box.height <= 0) return;
        Window window = shown instanceof Window own ? own : SwingUtilities.getWindowAncestor(shown);
        if (window != null && window != frame) {
            seen.add(window);
            boolean focused = window == active || active != null && window.getOwner() == active;
            layer = focused ? ACTIVE : layer == FLOATING ? FLOATING : BEHIND;
        }
        String drawnBy = type == null ? "" : ",\"class\":" + quote(type);
        areas.add("{\"name\":" + quote(name) + ",\"box\":" + box(box) + ",\"layer\":" + layer + drawnBy + "}");
    }

    private static final long BOOT_MS = System.currentTimeMillis(); // StudyTrace tells a restarted IntelliJ by it
    private static final int MAX_EVENTS = 4096, MAX_REPLY_CHARS = 12_000; // codegrits_control reads 16,384 bytes
    private record Event(long seq, long unixMs, String json) {}
    private static final ArrayDeque<Event> events = new ArrayDeque<>(); // guarded by itself; numbered without a gap
    private static long nextSeq = 1, evictedUntilMs; // guarded by events

    /**
     * "ok suggestions {json}": the inline-suggestion events the caller has not yet stored, oldest first, as many as fit
     * in a reply. The command is "suggestions BOOT_MS SEQ SINCE_MS": the caller has stored every event up to SEQ from the
     * bridge that started at BOOT_MS, and wants none recorded before SINCE_MS (its session's start: IntelliJ may have
     * stayed open since the last), and those are let go now; nothing else is, so a reply that never arrives is sent
     * again. Each event has its number (``seq``); when more than MAX_EVENTS wait the oldest goes, and
     * ``evicted_until_ms`` is when the newest let go that way was recorded, so a gap in the numbers, or before the
     * caller's first event, shows.
     * Listening starts at the first request; each one also measures again the suggestions showing.
     */
    private static String suggestions(String command) {
        ApplicationManager.getApplication().invokeLater(() -> {
            try {
                Suggestions.listen();
            } catch (Throwable ignored) {
                // an IDE without IntelliJ's inline completion API: no events
            }
        }, ModalityState.any());
        long stored = 0, since = 0;
        String[] parts = command.split(" ");
        try {
            if (parts.length == 4) {
                since = Long.parseLong(parts[3]);
                if (Long.parseLong(parts[1]) == BOOT_MS) stored = Long.parseLong(parts[2]);
            }
        } catch (NumberFormatException ignored) {
            stored = since = 0; // nothing is let go
        }
        StringBuilder taken = new StringBuilder();
        long first = 0, last = 0, evicted;
        synchronized (events) {
            while (!events.isEmpty() && (events.peekFirst().seq() <= stored || events.peekFirst().unixMs() < since)) {
                events.removeFirst();
            }
            for (Event event : events) {
                if (taken.length() > 0 && taken.length() + event.json().length() >= MAX_REPLY_CHARS) break;
                if (taken.length() > 0) taken.append(',');
                taken.append(event.json());
                if (first == 0) first = event.seq();
                last = event.seq();
            }
            evicted = evictedUntilMs;
        }
        return "ok suggestions {\"boot_ms\":" + BOOT_MS + ",\"evicted_until_ms\":" + evicted + ",\"first_seq\":" + first
            + ",\"last_seq\":" + last + ",\"events\":[" + taken + "]}";
    }

    private static void record(int editor, String fields) {
        long now = System.currentTimeMillis();
        synchronized (events) {
            if (events.size() >= MAX_EVENTS) evictedUntilMs = events.removeFirst().unixMs();
            long seq = nextSeq++;
            events.addLast(new Event(seq, now, "{\"seq\":" + seq + ",\"unix_ms\":" + now + ",\"editor\":" + editor + "," + fields + "}"));
        }
    }

    /**
     * Inline suggestions (GitHub Copilot's grey text, JetBrains' full-line completion): where IntelliJ draws a pending
     * one's text, as at most two areas, its first line (drawn within the line) and the lines below it, named by the
     * plugin that made it (inside the editor, the smaller area wins); and the events of each, from IntelliJ's own
     * listener, as "suggestions" gives them. Never the text: only its length. A class of its own, so that an IDE
     * without IntelliJ's inline completion API (2023.3 on) loses only these.
     */
    private static final class Suggestions {
        // all only on the UI thread (IntelliJ calls the listeners on it, and asserts so); weak, so a closed editor is let go
        private static final Set<InlineCompletionHandler> listened = Collections.newSetFromMap(new WeakHashMap<>());
        private static final Map<Editor, String> shown = new WeakHashMap<>(); // editors showing one: its last "drawn"
        private static final Set<Editor> measuring = Collections.newSetFromMap(new WeakHashMap<>());
        private static final Map<Editor, Integer> keys = new WeakHashMap<>(); // each editor's number in the events
        private static final Map<Editor, Integer> variants = new WeakHashMap<>(); // the variant each one shows
        private static final Map<Editor, String> screens = new WeakHashMap<>(); // the display each was last drawn on
        private static int lastKey;
        private static boolean subscribed;
        /** Measures a suggestion the moment its editor is shown or hidden (another tab chosen, its window minimised). */
        private static final HierarchyListener SHOWING = event -> {
            if ((event.getChangeFlags() & HierarchyEvent.SHOWING_CHANGED) == 0) return;
            for (Editor editor : new ArrayList<>(shown.keySet())) {
                if (editor.getContentComponent() == event.getComponent()) measure(editor);
            }
        };

        static void add(List<String> areas, Set<Window> seen, Editor editor, JFrame frame, Window active) {
            InlineCompletionContext context = InlineCompletionContext.Companion.getOrNull(editor);
            if (context == null || !context.isCurrentlyDisplaying()) return;
            String plugin = plugin(editor), name = plugin.isEmpty() ? "suggestion" : "suggestion:" + plugin;
            for (Rectangle box : boxes(editor, context)) {
                BridgeStartup.add(areas, seen, name, editor.getContentComponent(), box, frame, active, DOCKED, null);
            }
        }

        /** Listens to each editor's inline completion, from now on also to those IntelliJ installs later (a new editor,
         * or a handler replaced), and measures again each suggestion showing. */
        static void listen() {
            if (!subscribed) {
                subscribed = true;
                ApplicationManager.getApplication().getMessageBus().connect(ApplicationManager.getApplication()).subscribe(
                    InlineCompletionInstallListener.Companion.getTOPIC(), new InlineCompletionInstallListener() {
                        @Override
                        public void handlerInstalled(Editor editor, InlineCompletionHandler handler) {
                            watch(editor, handler);
                        }
                    });
            }
            for (Editor editor : EditorFactory.getInstance().getAllEditors()) {
                try {
                    InlineCompletionHandler handler = InlineCompletion.INSTANCE.getHandlerOrNull(editor);
                    if (handler != null) watch(editor, handler);
                } catch (Throwable ignored) {
                    // evidence only
                }
            }
            remeasure();
        }

        /** Measures again each suggestion showing: it may have scrolled, moved with its window, or gone behind a tab. */
        static void remeasure() {
            for (Editor editor : new ArrayList<>(shown.keySet())) measure(editor);
        }

        private static void watch(Editor editor, InlineCompletionHandler handler) {
            try {
                if (listened.add(handler)) handler.addEventListener(event -> on(editor, event));
            } catch (Throwable ignored) {
                // evidence only
            }
        }

        /** Records an event of ``editor``'s suggestion. Each editor has its own (one may stay pending in a split or a
         * tab left with the keyboard), so each event names its editor; a hide, change, switch or insert is recorded only
         * for a suggestion whose show was, and a change or switch only for the variant shown and its explicit switch. */
        private static void on(Editor editor, InlineCompletionEventType event) {
            try {
                int key = keys.computeIfAbsent(editor, e -> ++lastKey);
                boolean showing = shown.containsKey(editor);
                if (event instanceof InlineCompletionEventType.Request request) {
                    record(key, "\"event\":\"request\",\"plugin\":" + quote(plugin(request.getProvider()))
                        + ",\"trigger\":" + quote(name(request.getRequest().getEvent())));
                } else if (event instanceof InlineCompletionEventType.Show show) {
                    variants.put(editor, show.getVariantIndex());
                    if (!showing) { // its first element: later ones (and another variant's) extend it
                        record(key, "\"event\":\"show\",\"plugin\":" + quote(plugin(editor)));
                        shown.put(editor, "");
                        JComponent content = editor.getContentComponent();
                        if (!Arrays.asList(content.getHierarchyListeners()).contains(SHOWING)) content.addHierarchyListener(SHOWING);
                    }
                    later(editor);
                } else if (event instanceof InlineCompletionEventType.Change change) {
                    Integer variant = variants.get(editor);
                    if (showing && (variant == null || variant == change.getVariantIndex())) {
                        record(key, "\"event\":\"change\",\"chars_change\":" + change.getLengthChange()
                            + ",\"trigger\":" + quote(name(change.getEvent())));
                    }
                    later(editor);
                } else if (event instanceof InlineCompletionEventType.VariantSwitched switched) {
                    variants.put(editor, switched.getToVariantIndex());
                    if (showing && switched.getExplicit()) record(key, "\"event\":\"switch\"");
                    later(editor);
                } else if (event instanceof InlineCompletionEventType.Insert) {
                    if (showing) record(key, "\"event\":\"insert\"");
                } else if (event instanceof InlineCompletionEventType.Hide hide) {
                    if (shown.remove(editor) != null) {
                        record(key, "\"event\":\"hide\",\"reason\":" + quote(hide.getFinishType().name()));
                    }
                    variants.remove(editor);
                }
            } catch (Throwable ignored) {
                // evidence only
            }
        }

        /** The simple name of an event's class, such as "DocumentChange", "InsertNextWord" or Copilot's "Cycling". */
        private static String name(Object event) {
            if (event == null) return "";
            String simple = event.getClass().getSimpleName();
            if (!simple.isEmpty()) return simple;
            String full = event.getClass().getName();
            return full.substring(Math.max(full.lastIndexOf('.'), full.lastIndexOf('$')) + 1);
        }

        /** Measures once IntelliJ has drawn what it just changed; several changes in a row are measured once. */
        private static void later(Editor editor) {
            if (!measuring.add(editor)) return;
            ApplicationManager.getApplication().invokeLater(() -> {
                measuring.remove(editor);
                measure(editor);
            }, ModalityState.any());
        }

        /** Records where the suggestion showing in ``editor`` is drawn, its size, and the editor's line height, when
         * that changed since last recorded: no boxes while the editor is not on the screen (behind another tab, or its
         * window hidden), so that no fixation counts for a suggestion no one could see. */
        private static void measure(Editor editor) {
            try {
                InlineCompletionContext context = InlineCompletionContext.Companion.getOrNull(editor);
                JComponent content = editor.getContentComponent();
                if (!shown.containsKey(editor) || context == null || !context.isCurrentlyDisplaying()) return;
                boolean visible = content.isShowing();
                String screen = visible ? box(content.getGraphicsConfiguration().getBounds()) : screens.get(editor);
                if (screen == null) return; // not yet seen on any display
                screens.put(editor, screen);
                String text = context.textToInsert();
                int lines = text.isEmpty() ? 0 : 1;
                for (int i = 0; i < text.length(); i++) if (text.charAt(i) == '\n') lines++;
                StringBuilder boxes = new StringBuilder();
                if (visible) {
                    for (Rectangle box : boxes(editor, context)) boxes.append(boxes.length() > 0 ? "," : "").append(box(box));
                }
                String fields = "\"event\":\"drawn\",\"boxes\":[" + boxes + "],\"screen\":" + screen
                    + ",\"line_height\":" + editor.getLineHeight() + ",\"chars\":" + text.length() + ",\"lines\":" + lines;
                if (!fields.equals(shown.get(editor))) {
                    shown.put(editor, fields);
                    record(keys.computeIfAbsent(editor, e -> ++lastKey), fields);
                }
            } catch (Throwable ignored) {
                // evidence only
            }
        }

        /** The visible part of the suggestion's first line and of the lines below it, in the screen's points. */
        private static List<Rectangle> boxes(Editor editor, InlineCompletionContext context) {
            List<Rectangle> found = new ArrayList<>();
            Integer start = context.startOffset(), end = context.endOffset();
            JComponent content = editor.getContentComponent();
            if (start == null || end == null || !content.isShowing()) return found;
            // One of more than a line folds the rest of the caret's line and is drawn after that fold, at the line's end
            Document document = editor.getDocument();
            int last = document.getLineEndOffset(document.getLineNumber(Math.min(end, document.getTextLength())));
            Rectangle visible = content.getVisibleRect();
            InlayModel inlays = editor.getInlayModel();
            for (Rectangle drawn : new Rectangle[] {
                union(inlays.getInlineElementsInRange(start, last, InlineCompletionLineRenderer.class), visible),
                union(inlays.getBlockElementsInRange(start, last, InlineCompletionLineRenderer.class), visible),
            }) {
                if (drawn == null) continue;
                Point corner = drawn.getLocation();
                SwingUtilities.convertPointToScreen(corner, content);
                found.add(new Rectangle(corner, drawn.getSize()));
            }
            return found;
        }

        /** The visible part of these inlays, in the editor's content component, or null when none of it shows. */
        private static Rectangle union(List<? extends Inlay<?>> drawn, Rectangle visible) {
            Rectangle all = null;
            for (Inlay<?> inlay : drawn) {
                Rectangle bounds = inlay.isValid() ? inlay.getBounds() : null; // null when folded away
                Rectangle part = bounds == null ? null : bounds.intersection(visible);
                if (part == null || part.isEmpty()) continue;
                all = all == null ? part : all.union(part);
            }
            return all;
        }

        /** The ID of the plugin whose provider made the suggestion showing in ``editor``, such as "com.github.copilot". */
        private static String plugin(Editor editor) {
            InlineCompletionSession session = InlineCompletionSession.Companion.getOrNull(editor);
            return session == null ? "" : plugin(session.getProvider().getClass());
        }

        private static String plugin(Class<?> provider) {
            PluginDescriptor plugin = provider == null ? null : PluginManager.getPluginByClass(provider);
            return plugin == null ? "" : plugin.getPluginId().getIdString();
        }
    }

    private static String box(Rectangle r) {
        return "[" + r.x + "," + r.y + "," + r.width + "," + r.height + "]";
    }

    /** A JSON string in ASCII: tool window IDs are the IDE's or a plugin's own text. */
    private static String quote(String text) {
        StringBuilder out = new StringBuilder("\"");
        for (char c : text.toCharArray()) {
            if (c == '"' || c == '\\') out.append('\\').append(c);
            else if (c < 0x20 || c > 0x7e) out.append(String.format("\\u%04x", (int) c));
            else out.append(c);
        }
        return out.append('"').toString();
    }

    private static String dispatch(String command) {
        try {
            Project[] projects = ProjectManager.getInstance().getOpenProjects();
            if (projects.length != 1) return "error Open exactly one IntelliJ project before using the bridge";
            AnAction action = ActionManager.getInstance().getAction("CodeGRITS.StartStopTracking");
            if (action == null) return "error CodeGRITS action is unavailable";
            DataContext context = SimpleDataContext.getProjectContext(projects[0]);
            AnActionEvent event = AnActionEvent.createEvent(action, context, action.getTemplatePresentation().clone(), "StudyTrace", ActionUiKind.NONE, null);
            action.update(event);
            String text = event.getPresentation().getText();
            boolean running;
            if ("Stop Tracking".equals(text)) running = true;
            else if ("Start Tracking".equals(text)) running = false;
            else return "error Unexpected CodeGRITS state";
            if ("status".equals(command)) return "ok " + (running ? "running" : "stopped");
            if (!"start".equals(command) && !"stop".equals(command)) return "error Unknown command";
            if (ModalityState.current() != ModalityState.nonModal()) {
                return "error Close the open IntelliJ dialog, then try again";
            }
            if ("start".equals(command) == running) return "error CodeGRITS is already " + (running ? "running" : "stopped");
            action.actionPerformed(event);
            action.update(event);
            boolean nowRunning = "Stop Tracking".equals(event.getPresentation().getText());
            if (nowRunning != "start".equals(command)) return "error CodeGRITS did not change state";
            return "ok " + (nowRunning ? "running" : "stopped");
        } catch (Exception error) {
            LOG.warn("CodeGRITS action failed", error);
            return "error CodeGRITS action failed: " + error.getClass().getSimpleName();
        }
    }
}
