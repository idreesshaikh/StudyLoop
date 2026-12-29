/* What the questionnaire's window itself says to participants, by language. In a language without words here it says
 * it in English; the questions can be in any language. */
export interface Words {
  next: string;
  back: string;
  submit: string;
  skip: string;
  /** Goes on although a question has no answer. */
  anyway: string;
  missing: string;
  needed: string;
  number: string;
  other: string;
  thanks: string;
  tell: string;
  done: string;
  yes: string;
  no: string;
  /** Before the first picture. */
  begin: string;
}

const KEYS = ["next", "back", "submit", "skip", "anyway", "missing", "needed", "number", "other", "thanks", "tell", "done", "yes", "no", "begin"] as const;

const WORDS: Record<string, readonly string[]> = {
  en: ["Continue", "Back", "Submit Answers", "Skip This Questionnaire", "Continue Anyway", "Please answer this question, or leave it out.", "Please answer this question.", "Please enter a number", "Other", "Thank you", "Please tell the researcher that you have finished.", "Done", "Yes", "No", "Press the space bar to begin."],
  de: ["Weiter", "Zurück", "Antworten absenden", "Fragebogen überspringen", "Trotzdem weiter", "Bitte beantworten Sie diese Frage oder lassen Sie sie aus.", "Bitte beantworten Sie diese Frage.", "Bitte geben Sie eine Zahl ein", "Andere", "Vielen Dank", "Bitte sagen Sie der Versuchsleitung, dass Sie fertig sind.", "Fertig", "Ja", "Nein", "Drücken Sie die Leertaste, um zu beginnen."],
  fr: ["Continuer", "Retour", "Envoyer les réponses", "Passer ce questionnaire", "Continuer quand même", "Veuillez répondre à cette question ou la laisser de côté.", "Veuillez répondre à cette question.", "Veuillez saisir un nombre", "Autre", "Merci", "Veuillez signaler que vous avez terminé.", "Terminé", "Oui", "Non", "Appuyez sur la barre d’espace pour commencer."],
  es: ["Continuar", "Atrás", "Enviar respuestas", "Omitir este cuestionario", "Continuar de todos modos", "Responda a esta pregunta o déjela en blanco.", "Responda a esta pregunta.", "Escriba un número", "Otro", "Gracias", "Avise de que ha terminado.", "Listo", "Sí", "No", "Pulse la barra espaciadora para empezar."],
  it: ["Continua", "Indietro", "Invia le risposte", "Salta questo questionario", "Continua comunque", "Risponda a questa domanda o la lasci in bianco.", "Risponda a questa domanda.", "Inserisca un numero", "Altro", "Grazie", "Avvisi che ha finito.", "Fine", "Sì", "No", "Prema la barra spaziatrice per iniziare."],
  pt: ["Continuar", "Voltar", "Enviar respostas", "Pular este questionário", "Continuar assim mesmo", "Responda a esta pergunta ou deixe-a em branco.", "Responda a esta pergunta.", "Digite um número", "Outro", "Obrigado", "Avise que você terminou.", "Concluído", "Sim", "Não", "Pressione a barra de espaço para começar."],
  nl: ["Verder", "Terug", "Antwoorden versturen", "Deze vragenlijst overslaan", "Toch verder", "Beantwoord deze vraag of sla de vraag over.", "Beantwoord deze vraag.", "Vul een getal in", "Anders", "Bedankt", "Laat de onderzoeker weten dat u klaar bent.", "Klaar", "Ja", "Nee", "Druk op de spatiebalk om te beginnen."],
  sv: ["Fortsätt", "Tillbaka", "Skicka svaren", "Hoppa över enkäten", "Fortsätt ändå", "Svara på frågan eller hoppa över den.", "Svara på frågan.", "Ange ett tal", "Annat", "Tack", "Säg till forskaren att du är klar.", "Klar", "Ja", "Nej", "Tryck på mellanslagstangenten för att börja."],
  da: ["Fortsæt", "Tilbage", "Send svar", "Spring dette spørgeskema over", "Fortsæt alligevel", "Besvar spørgsmålet, eller spring det over.", "Besvar spørgsmålet.", "Skriv et tal", "Andet", "Tak", "Sig til forskeren, at du er færdig.", "Færdig", "Ja", "Nej", "Tryk på mellemrumstasten for at begynde."],
  nb: ["Fortsett", "Tilbake", "Send svar", "Hopp over dette spørreskjemaet", "Fortsett likevel", "Svar på spørsmålet, eller hopp over det.", "Svar på spørsmålet.", "Skriv inn et tall", "Annet", "Takk", "Si fra til forskeren at du er ferdig.", "Ferdig", "Ja", "Nei", "Trykk på mellomromstasten for å begynne."],
  fi: ["Jatka", "Takaisin", "Lähetä vastaukset", "Ohita tämä kysely", "Jatka silti", "Vastaa kysymykseen tai jätä se väliin.", "Vastaa kysymykseen.", "Kirjoita luku", "Muu", "Kiitos", "Kerro tutkijalle, että olet valmis.", "Valmis", "Kyllä", "Ei", "Aloita painamalla välilyöntinäppäintä."],
  pl: ["Dalej", "Wstecz", "Wyślij odpowiedzi", "Pomiń ten kwestionariusz", "Przejdź dalej mimo to", "Proszę odpowiedzieć na to pytanie lub je pominąć.", "Proszę odpowiedzieć na to pytanie.", "Proszę wpisać liczbę", "Inne", "Dziękujemy", "Proszę powiedzieć osobie prowadzącej badanie, że to już koniec.", "Gotowe", "Tak", "Nie", "Naciśnij spację, aby rozpocząć."],
  cs: ["Pokračovat", "Zpět", "Odeslat odpovědi", "Přeskočit tento dotazník", "Přesto pokračovat", "Odpovězte prosím na tuto otázku, nebo ji vynechte.", "Odpovězte prosím na tuto otázku.", "Zadejte prosím číslo", "Jiné", "Děkujeme", "Řekněte prosím výzkumníkovi, že jste hotovi.", "Hotovo", "Ano", "Ne", "Začněte stisknutím mezerníku."],
  tr: ["Devam", "Geri", "Yanıtları gönder", "Bu anketi atla", "Yine de devam et", "Lütfen bu soruyu yanıtlayın ya da boş bırakın.", "Lütfen bu soruyu yanıtlayın.", "Lütfen bir sayı girin", "Diğer", "Teşekkürler", "Lütfen araştırmacıya bitirdiğinizi söyleyin.", "Bitti", "Evet", "Hayır", "Başlamak için boşluk çubuğuna basın."],
  ru: ["Далее", "Назад", "Отправить ответы", "Пропустить эту анкету", "Всё равно продолжить", "Ответьте на этот вопрос или пропустите его.", "Ответьте на этот вопрос.", "Введите число", "Другое", "Спасибо", "Сообщите исследователю, что вы закончили.", "Готово", "Да", "Нет", "Нажмите пробел, чтобы начать."],
  uk: ["Далі", "Назад", "Надіслати відповіді", "Пропустити цю анкету", "Усе одно продовжити", "Дайте відповідь на це запитання або пропустіть його.", "Дайте відповідь на це запитання.", "Введіть число", "Інше", "Дякуємо", "Повідомте дослідника, що ви закінчили.", "Готово", "Так", "Ні", "Натисніть пробіл, щоб почати."],
  ar: ["متابعة", "رجوع", "إرسال الإجابات", "تخطي هذا الاستبيان", "المتابعة على أي حال", "يرجى الإجابة عن هذا السؤال أو تركه.", "يرجى الإجابة عن هذا السؤال.", "يرجى إدخال رقم", "أخرى", "شكرًا لك", "يرجى إخبار الباحث بأنك انتهيت.", "تم", "نعم", "لا", "اضغط على شريط المسافة للبدء."],
  hi: ["आगे बढ़ें", "वापस", "उत्तर जमा करें", "यह प्रश्नावली छोड़ें", "फिर भी आगे बढ़ें", "कृपया इस प्रश्न का उत्तर दें या इसे छोड़ दें।", "कृपया इस प्रश्न का उत्तर दें।", "कृपया एक संख्या लिखें", "अन्य", "धन्यवाद", "कृपया शोधकर्ता को बताएँ कि आपका काम पूरा हो गया है।", "पूरा हुआ", "हाँ", "नहीं", "शुरू करने के लिए स्पेस बार दबाएँ।"],
  zh: ["继续", "返回", "提交答案", "跳过此问卷", "仍然继续", "请回答此问题，或将其留空。", "请回答此问题。", "请输入数字", "其他", "谢谢", "请告诉研究人员您已完成。", "完成", "是", "否", "按空格键开始。"],
  ja: ["次へ", "戻る", "回答を送信", "このアンケートをスキップ", "このまま進む", "この質問に答えるか、空欄のままにしてください。", "この質問に答えてください。", "数字を入力してください", "その他", "ありがとうございました", "終わったことを実験者にお伝えください。", "完了", "はい", "いいえ", "スペースキーを押して始めてください。"],
  ko: ["계속", "뒤로", "답변 제출", "이 설문 건너뛰기", "그래도 계속", "이 질문에 답하거나 비워 두세요.", "이 질문에 답해 주세요.", "숫자를 입력해 주세요", "기타", "감사합니다", "연구자에게 끝났다고 말씀해 주세요.", "완료", "예", "아니요", "시작하려면 스페이스 바를 누르세요."],
};

/** More languages people often ask in. Their buttons stay in English. */
const OTHERS = ["af", "bg", "bn", "ca", "el", "et", "eu", "fa", "fil", "ga", "gl", "he", "hr", "hu", "id", "is", "lt", "lv", "mi", "ms", "ro", "sk", "sl", "sq", "sr", "sw", "ta", "th", "ur", "vi", "zu"];

/** The words of a language, or the English ones. "pt-BR" has those of "pt". */
export function wordsOf(language: string): Words {
  const words = WORDS[language] ?? WORDS[language.split("-")[0]] ?? WORDS.en;
  return Object.fromEntries(KEYS.map((key, i) => [key, words[i]])) as unknown as Words;
}
export const hasWords = (language: string) => language in WORDS || language.split("-")[0] in WORDS;

/** What a language is called, for whoever makes the study: "German". */
export function languageName(language: string): string {
  try {
    return new Intl.DisplayNames(["en"], { type: "language" }).of(language) ?? language;
  } catch {
    return language;
  }
}

export const LANGUAGES = [...Object.keys(WORDS), ...OTHERS].sort((a, b) => languageName(a).localeCompare(languageName(b)));

/** Which way a language is written. */
export const directionOf = (language: string) => (["ar", "he", "fa", "ur"].includes(language.split("-")[0]) ? "rtl" : "ltr");
