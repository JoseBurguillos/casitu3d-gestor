import { Html, Head, Main, NextScript } from 'next/document'

export default function Document() {
  return <Html lang="es">
    <Head>
      <meta name="robots" content="noindex"/>
      <meta name="theme-color" content="#18212b"/>
      <link rel="manifest" href="/panel/manifiesto.webmanifest"/>
      <link rel="icon" href="/marca/icono-192.png"/>
      <link rel="apple-touch-icon" href="/marca/icono-192.png"/>
      <link rel="stylesheet" href="/panel/app.css"/>
    </Head>
    <body>
      <Main/>
      <script src="/panel/pwa.js"/>
      <script src="/panel/taller.js"/>
      <script src="/panel/app.js"/>
      <NextScript/>
    </body>
  </Html>
}
