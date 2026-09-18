package cz.loschmidt.openbis.llpybis;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Maps a terminal {@code that*} criterion method to the value class it wraps its argument in.
 *
 * <p>That mapping only exists inside Java method bodies ({@code thatEquals} ->
 * {@code new StringEqualToValue(...)}), so it cannot be reflected. It is read from the
 * {@code *FieldSearchCriteria} sources instead of hardcoded, so it follows upstream.
 */
public final class CriterionValues
{
    private static final Pattern METHOD = Pattern.compile(
            "public\\s+(?:final\\s+)?void\\s+(that\\w+)\\s*\\(([^)]*)\\)\\s*\\{(.*?)\\n    \\}",
            Pattern.DOTALL);

    private static final Pattern VALUE = Pattern.compile("new\\s+(\\w+Value)\\s*\\(");

    private CriterionValues()
    {
    }

    /** {@code {criteria class simple name: {method: value class simple name}}}. */
    public static Map<String, Map<String, String>> parse(Path searchPackage) throws IOException
    {
        Map<String, Map<String, String>> out = new LinkedHashMap<>();
        if (!Files.isDirectory(searchPackage))
        {
            throw new IOException("search criteria sources not found: " + searchPackage);
        }
        try (var files = Files.list(searchPackage))
        {
            for (Path p : files.sorted().toList())
            {
                String file = p.getFileName().toString();
                if (!file.endsWith("FieldSearchCriteria.java"))
                {
                    continue;
                }
                String src = Files.readString(p, StandardCharsets.UTF_8);
                Map<String, String> methods = new LinkedHashMap<>();
                Matcher m = METHOD.matcher(src);
                while (m.find())
                {
                    Matcher v = VALUE.matcher(m.group(3));
                    if (!v.find())
                    {
                        continue;
                    }
                    // Overloads differ by argument type and wrap the value differently:
                    // thatIsLaterThanOrEqualTo(Date) -> DateObjectLaterThanOrEqualToValue,
                    // (String) -> DateLaterThanOrEqualToValue. Python hands over a string, so the
                    // String overload is the correct one and must win.
                    boolean takesString = m.group(2).contains("String");
                    if (takesString || !methods.containsKey(m.group(1)))
                    {
                        methods.put(m.group(1), v.group(1));
                    }
                }
                if (!methods.isEmpty())
                {
                    out.put(file.substring(0, file.length() - 5), methods);
                }
            }
        }
        return out;
    }
}
