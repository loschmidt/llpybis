package cz.loschmidt.openbis.llpybis;

import java.io.File;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;

/**
 * Entry point: {@code Main <api-jar> <output-dir> [extra-classpath-entry...]}
 *
 * <p>The extra classpath entries take precedence over the jar. The build uses this to prepend the
 * API interfaces recompiled with {@code -parameters}, since the published jar carries no parameter
 * names and reflection would otherwise yield {@code arg0}, {@code arg1}, ….
 */
public class Main
{
    private static final String AS_API = "ch.ethz.sis.openbis.generic.asapi.v3.IApplicationServerApi";

    private static final String DSS_API = "ch.ethz.sis.openbis.generic.dssapi.v3.IDataStoreServerApi";

    /**
     * Methods whose Java body the generator does not recognise, recorded exactly.
     *
     * <p>These are genuinely bespoke (typed property accessors, spreadsheet cells) and are
     * emitted as stubs that raise {@code NotImplementedError}; the compat layer implements the
     * ones that matter by hand. The baseline is an exact set rather than a count, so a *new*
     * unrecognised shape fails the build even if openBIS drops an old one at the same time.
     *
     * <p>It lives with the generated output and is committed, so an openBIS upgrade shows up as a
     * reviewable diff of what became unported or stopped being so.
     */
    private static final String BASELINE = "unknown-bodies.txt";

    public static void main(String[] args) throws Exception
    {
        if (args.length < 3)
        {
            System.err.println("usage: Main <api-jar> <output-dir> <api-source-root> [extra-classpath...]");
            System.exit(2);
        }
        File jar = new File(args[0]);
        Path out = Paths.get(args[1]);
        Path apiSource = Paths.get(args[2]);
        List<File> extra = new ArrayList<>();
        for (int i = 3; i < args.length; i++)
        {
            extra.add(new File(args[i]));
        }

        System.err.println("llpybis generator");
        System.err.println("  jar: " + jar);

        Reflector r = new Reflector(jar, extra);
        Map<String, TypeModel> types = r.reflectTypes();
        List<MethodModel> as = r.reflectFacade(AS_API);
        List<MethodModel> dss = r.reflectFacade(DSS_API);

        long withFields = types.values().stream().filter(t -> !t.fields.isEmpty()).count();
        long enums = types.values().stream().filter(t -> !t.enumConstants.isEmpty()).count();
        System.err.println("  DTOs: " + types.size() + " (" + withFields + " with fields, " + enums + " enums)");
        System.err.println("  AS methods: " + as.size() + ", DSS methods: " + dss.size());

        if (as.isEmpty() || types.size() < 500)
        {
            throw new IllegalStateException("implausibly small reflection result - wrong jar?");
        }
        boolean named = as.stream().anyMatch(m -> m.paramNames.stream().anyMatch(n -> n.equals("sessionToken")));
        if (!named)
        {
            throw new IllegalStateException(
                    "parameter names missing - recompile the API interfaces with -parameters");
        }

        // Behaviour comes from the Java bodies, not from method names: see BodyAnalyzer.
        // Both trees: the DSS DTOs are a separate package and were being skipped, so classes
        // like DataSetFileSearchCriteria lost every builder they declare.
        Path dtoRoot = apiSource.resolve("ch/ethz/sis/openbis/generic/asapi/v3/dto");
        Path dssDtoRoot = apiSource.resolve("ch/ethz/sis/openbis/generic/dssapi/v3/dto");
        BodyAnalyzer analyzer = new BodyAnalyzer(dtoRoot, dssDtoRoot);
        // Overloads share a Class#method key, so the distinct count is what the baseline tracks.
        long distinctUnknown = analyzer.unknownMethods().stream()
                .map(u -> u.split(" {2}")[0]).distinct().count();
        System.err.println("  method bodies: " + analyzer.size() + " analysed, "
                + distinctUnknown + " of unrecognised shape");
        if (analyzer.size() < 2000)
        {
            throw new IllegalStateException("implausibly few method bodies parsed from " + dtoRoot);
        }
        Emitter e = new Emitter(out, types, analyzer);
        e.emitTypeTable();
        e.emitDtos();
        e.emitFacade(as, dss);
        java.util.SortedSet<String> missing = e.missingMethods();
        missing.addAll(e.danglingDelegations());
        if (!missing.isEmpty())
        {
            missing.forEach(x -> System.err.println("    NOT EMITTED: " + x));
            throw new IllegalStateException(missing.size() + " Java method(s) were neither "
                    + "emitted, inherited, skipped nor stubbed (or call a method that is not)");
        }
        // After emission: a body can be recognised and still be unportable, so what was actually
        // stubbed is the honest baseline, not what the analyser failed to classify.
        checkBaseline(out.resolve(BASELINE), e.stubbedMethods());
        System.err.println("done -> " + out);
    }

    /**
     * Compares the methods emitted as stubs against the checked-in baseline.
     *
     * <p>A method that disappears upstream is fine and the baseline is rewritten; a *new* one
     * fails, because it means openBIS introduced a shape the generator would silently skip.
     */
    private static void checkBaseline(Path baselineFile, java.util.SortedSet<String> current)
            throws Exception
    {
        java.util.SortedSet<String> known = new java.util.TreeSet<>();
        if (java.nio.file.Files.exists(baselineFile))
        {
            for (String line : java.nio.file.Files.readAllLines(baselineFile))
            {
                String t = line.strip();
                if (!t.isEmpty() && !t.startsWith("#"))
                {
                    known.add(t);
                }
            }
        }

        java.util.SortedSet<String> added = new java.util.TreeSet<>(current);
        added.removeAll(known);
        if (!added.isEmpty() && !known.isEmpty())
        {
            added.forEach(a -> System.err.println("    NEW unported method: " + a));
            throw new IllegalStateException(added.size()
                    + " method(s) the generator could not port appeared upstream. "
                    + "Teach BodyAnalyzer the shape, or add them to " + baselineFile.getFileName()
                    + " if a NotImplementedError stub is the right answer.");
        }

        java.util.SortedSet<String> gone = new java.util.TreeSet<>(known);
        gone.removeAll(current);
        if (!gone.isEmpty())
        {
            System.err.println("  " + gone.size() + " previously unported method(s) are gone");
        }
        if (!current.equals(known))
        {
            StringBuilder sb = new StringBuilder(
                    "# Methods emitted as stubs raising NotImplementedError: either their Java\n"
                    + "# body has a shape BodyAnalyzer does not recognise, or it is recognised but\n"
                    + "# cannot be ported (a call forwarded to a Java collection field).\n"
                    + "# Regenerated by :llpybis:generate; a NEW entry fails the build.\n");
            current.forEach(c -> sb.append(c).append("\n"));
            java.nio.file.Files.writeString(baselineFile, sb.toString());
            System.err.println("  baseline updated: " + baselineFile.getFileName());
        }
    }
}
